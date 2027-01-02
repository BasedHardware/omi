// ignore: unused_import
import 'package:intl/intl.dart' as intl;
import 'app_localizations.dart';

// ignore_for_file: type=lint

/// The translations for Indonesian (`id`).
class AppLocalizationsId extends AppLocalizations {
  AppLocalizationsId([String locale = 'id']) : super(locale);

  @override
  String get chunkTimelineSharing => 'Bagikan laporan keandalan perekaman';

  @override
  String get chunkTimelineSharingDescription =>
      'Kirim waktu perekaman, status unggahan, dan kondisi perangkat ke dukungan Omi untuk membantu menyelidiki rekaman yang hilang. Laporan tidak berisi audio atau transkrip.';

  @override
  String get sessionExpiredSignInAgain => 'Sesi berakhir — masuk lagi.';

  @override
  String get appTitle => 'Omi';

  @override
  String get conversationTab => 'Percakapan';

  @override
  String get transcriptTab => 'Transkrip';

  @override
  String get actionItemsTab => 'Tugas';

  @override
  String get deleteConversationTitle => 'Hapus Percakapan?';

  @override
  String get conversationDeleteCloudWarning =>
      'Salinan di cloud akan dihapus dari akun Anda dan semua perangkat yang disinkronkan. Penghapusan bersifat permanen setelah waktu untuk membatalkan habis.';

  @override
  String get deleteConversationMessage =>
      'Tugas, audio, dan kenangan terkait juga dihapus. Kenangan yang Anda tulis atau edit tetap tersimpan.';

  @override
  String get confirm => 'Konfirmasi';

  @override
  String get cancel => 'Batal';

  @override
  String get ok => 'Oke';

  @override
  String get delete => 'Hapus';

  @override
  String get add => 'Tambah';

  @override
  String get update => 'Perbarui';

  @override
  String get save => 'Simpan';

  @override
  String get edit => 'Edit';

  @override
  String get close => 'Tutup';

  @override
  String get clear => 'Bersihkan';

  @override
  String get copyTranscript => 'Salin transkrip';

  @override
  String get copySummary => 'Salin ringkasan';

  @override
  String get copyConversationId => 'Salin ID percakapan';

  @override
  String get conversationIdCopied => 'ID percakapan disalin ke papan klip';

  @override
  String get testPrompt => 'Uji Prompt';

  @override
  String get reprocessConversation => 'Proses Ulang Percakapan';

  @override
  String get deleteConversation => 'Hapus Percakapan';

  @override
  String get contentCopied => 'Konten disalin ke clipboard';

  @override
  String get failedToUpdateStarred => 'Gagal memperbarui status bintang.';

  @override
  String get conversationUrlNotShared => 'URL percakapan tidak dapat dibagikan.';

  @override
  String get errorProcessingConversation => 'Terjadi kesalahan saat memproses percakapan. Silakan coba lagi nanti.';

  @override
  String get noInternetConnection => 'Tidak ada koneksi internet';

  @override
  String get unableToDeleteConversation => 'Tidak Dapat Menghapus Percakapan';

  @override
  String get somethingWentWrong => 'Terjadi kesalahan! Silakan coba lagi nanti.';

  @override
  String get copyErrorMessage => 'Salin pesan kesalahan';

  @override
  String get errorCopied => 'Pesan kesalahan disalin ke clipboard';

  @override
  String get remaining => 'Tersisa';

  @override
  String get loading => 'Memuat…';

  @override
  String get loadingDuration => 'Memuat durasi…';

  @override
  String secondsCount(int count) {
    return '$count detik';
  }

  @override
  String get people => 'Orang';

  @override
  String get addNewPerson => 'Tambah Orang Baru';

  @override
  String get editPerson => 'Edit Orang';

  @override
  String get createPersonHint => 'Buat orang baru dan latih Omi untuk mengenali suara mereka juga!';

  @override
  String get speechProfile => 'Profil Suara';

  @override
  String sampleNumber(int number) {
    return 'Sampel $number';
  }

  @override
  String get settings => 'Pengaturan';

  @override
  String get language => 'Bahasa';

  @override
  String get selectLanguage => 'Pilih Bahasa';

  @override
  String get deleting => 'Menghapus…';

  @override
  String get pleaseCompleteAuthentication =>
      'Silakan selesaikan autentikasi di browser Anda. Setelah selesai, kembali ke aplikasi.';

  @override
  String get failedToStartAuthentication => 'Gagal memulai autentikasi';

  @override
  String get importStarted => 'Impor dimulai! Anda akan diberi tahu saat selesai.';

  @override
  String get failedToStartImport => 'Gagal memulai impor. Silakan coba lagi.';

  @override
  String get couldNotAccessFile => 'Tidak dapat mengakses file yang dipilih';

  @override
  String get askOmi => 'Tanya Omi';

  @override
  String get done => 'Selesai';

  @override
  String get disconnected => 'Terputus';

  @override
  String get searching => 'Mencari';

  @override
  String get connectDevice => 'Hubungkan Perangkat';

  @override
  String get monthlyLimitReached => 'Anda telah mencapai batas bulanan.';

  @override
  String get checkUsage => 'Periksa Penggunaan';

  @override
  String get syncingRecordings => 'Menyinkronkan rekaman';

  @override
  String get recordingsToSync => 'Rekaman untuk disinkronkan';

  @override
  String get allCaughtUp => 'Semua sudah tersinkronisasi';

  @override
  String get sync => 'Sinkronkan';

  @override
  String get pendantUpToDate => 'Pendant sudah terbaru';

  @override
  String get allRecordingsSynced => 'Semua rekaman sudah tersinkronisasi';

  @override
  String get syncingInProgress => 'Sinkronisasi sedang berlangsung';

  @override
  String get readyToSync => 'Siap untuk disinkronkan';

  @override
  String get tapSyncToStart => 'Ketuk Sinkronkan untuk memulai';

  @override
  String get pendantStopQuestionTitle => 'Mengapa Anda berhenti mengenakan Pendant?';

  @override
  String get pendantStopReasonUncomfortable => 'Tidak nyaman dipakai';

  @override
  String get pendantStopReasonHabit => 'Saya sering lupa atau tidak pernah terbiasa';

  @override
  String get pendantStopReasonCharging => 'Pengisian dayanya merepotkan';

  @override
  String get pendantStopReasonValue => 'Kurang bermanfaat';

  @override
  String get pendantStopReasonDevice => 'Ada masalah dengan perangkat';

  @override
  String get pendantStopReasonOther => 'Lainnya';

  @override
  String get pendantStopOptionalNote => 'Tambahkan catatan (opsional)';

  @override
  String get pendantStopSendNote => 'Kirim catatan';

  @override
  String get pendantStopQuestionThanks => 'Terima kasih telah membagikan masukan Anda';

  @override
  String get pendantNotConnected => 'Pendant tidak terhubung. Hubungkan untuk menyinkronkan.';

  @override
  String get everythingSynced => 'Semuanya sudah tersinkronisasi.';

  @override
  String get recordingsNotSynced => 'Anda memiliki rekaman yang belum disinkronkan.';

  @override
  String get syncingBackground => 'Kami akan terus menyinkronkan rekaman Anda di latar belakang.';

  @override
  String get noConversationsYet => 'Belum ada percakapan';

  @override
  String get noStarredConversations => 'Tidak ada percakapan berbintang';

  @override
  String get starConversationHint => 'Untuk memberi bintang pada percakapan, buka dan ketuk ikon bintang di header.';

  @override
  String get searchConversations => 'Cari percakapan';

  @override
  String selectedCount(int count) {
    return '$count dipilih';
  }

  @override
  String get merge => 'Gabungkan';

  @override
  String get mergeConversations => 'Gabungkan Percakapan';

  @override
  String mergeConversationsMessage(int count) {
    return 'Ini akan menggabungkan $count percakapan menjadi satu. Percakapan asli akan dihapus dan tidak dapat dipulihkan.';
  }

  @override
  String get mergingInBackground => 'Menggabungkan di latar belakang. Ini mungkin memakan waktu sebentar.';

  @override
  String get failedToStartMerge => 'Gagal memulai penggabungan';

  @override
  String get askAnything => 'Tanyakan apa saja';

  @override
  String get noMessagesYet => 'Belum ada pesan!\nMengapa tidak memulai percakapan?';

  @override
  String get deletingMessages => 'Menghapus pesan Anda dari memori Omi…';

  @override
  String get messageCopied => '✨ Pesan disalin ke clipboard';

  @override
  String get cannotReportOwnMessage => 'Anda tidak dapat melaporkan pesan Anda sendiri.';

  @override
  String get reportMessage => 'Laporkan Pesan';

  @override
  String get reportMessageConfirm => 'Laporkan pesan ini?';

  @override
  String get messageReported => 'Pesan berhasil dilaporkan.';

  @override
  String get thankYouFeedback => 'Terima kasih atas masukan Anda!';

  @override
  String get clearChat => 'Hapus Obrolan';

  @override
  String get clearChatConfirm => 'Semua pesan di obrolan ini akan dihapus. Tindakan ini tidak dapat dibatalkan.';

  @override
  String get maxFilesLimit => 'Anda hanya dapat mengunggah 4 file sekaligus';

  @override
  String get chatWithOmi => 'Obrolan dengan Omi';

  @override
  String get apps => 'Aplikasi';

  @override
  String get noAppsFound => 'Tidak ada aplikasi yang ditemukan';

  @override
  String get tryAdjustingSearch => 'Coba sesuaikan pencarian atau filter Anda';

  @override
  String get createYourOwnApp => 'Buat Aplikasi Anda Sendiri';

  @override
  String get searchApps => 'Cari aplikasi';

  @override
  String get myApps => 'Dibuat oleh saya';

  @override
  String get installedApps => 'Aplikasi Terinstal';

  @override
  String get unableToFetchApps =>
      'Tidak dapat mengambil aplikasi :(\n\nSilakan periksa koneksi internet Anda dan coba lagi.';

  @override
  String get aboutOmi => 'Tentang Omi';

  @override
  String get privacyPolicy => 'Kebijakan Privasi';

  @override
  String get visitWebsite => 'Kunjungi Situs Web';

  @override
  String get helpOrInquiries => 'Bantuan atau Pertanyaan?';

  @override
  String get joinCommunity => 'Bergabung dengan komunitas!';

  @override
  String get deleteAccountTitle => 'Hapus Akun';

  @override
  String get deleteAccountConfirm => 'Apakah Anda yakin ingin menghapus akun Anda?';

  @override
  String get cannotBeUndone => 'Ini tidak dapat dibatalkan.';

  @override
  String get allDataErased => 'Kenangan dan percakapan Anda akan dihapus.';

  @override
  String get appsDisconnected => 'Aplikasi dan integrasi Anda akan diputuskan.';

  @override
  String get exportBeforeDelete =>
      'Anda dapat mengekspor data Anda sebelum menghapus akun, tetapi setelah dihapus, tidak dapat dipulihkan.';

  @override
  String get deleteAccountCheckbox =>
      'Saya memahami bahwa menghapus akun saya bersifat permanen dan semua data, termasuk memori dan percakapan, akan hilang dan tidak dapat dipulihkan.';

  @override
  String get areYouSure => 'Apakah Anda yakin?';

  @override
  String get deleteAccountFinal =>
      'Tindakan ini tidak dapat dibatalkan dan akan menghapus akun dan semua data terkait secara permanen. Apakah Anda yakin ingin melanjutkan?';

  @override
  String get deleteNow => 'Hapus Sekarang';

  @override
  String get goBack => 'Kembali';

  @override
  String get checkBoxToConfirm =>
      'Centang kotak untuk mengonfirmasi bahwa Anda memahami penghapusan akun bersifat permanen dan tidak dapat dibatalkan.';

  @override
  String get profile => 'Profil';

  @override
  String get name => 'Nama';

  @override
  String get email => 'Email';

  @override
  String get customVocabulary => 'Kosakata Kustom';

  @override
  String get identifyingOthers => 'Mengidentifikasi Orang Lain';

  @override
  String get paymentMethods => 'Metode Pembayaran';

  @override
  String get conversationDisplay => 'Tampilan Percakapan';

  @override
  String get dataPrivacy => 'Privasi Data';

  @override
  String get userId => 'ID Pengguna';

  @override
  String get notSet => 'Tidak diatur';

  @override
  String get userIdCopied => 'ID Pengguna disalin ke clipboard';

  @override
  String get systemDefault => 'Bawaan Sistem';

  @override
  String get planAndUsage => 'Paket & Penggunaan';

  @override
  String get offlineSync => 'Sinkronisasi luring';

  @override
  String get autoSync => 'Sinkronisasi otomatis';

  @override
  String get autoSyncDescription => 'Sinkronkan rekaman offline secara otomatis saat perangkat Anda terhubung';

  @override
  String get omiButtonActions => 'Tindakan Tombol Omi';

  @override
  String get deviceSettings => 'Pengaturan Perangkat';

  @override
  String get integrations => 'Integrasi';

  @override
  String get suggestFeature => 'Usulkan fitur';

  @override
  String get helpCenter => 'Pusat Bantuan';

  @override
  String get developerSettings => 'Pengaturan Pengembang';

  @override
  String get getOmiForMac => 'Dapatkan Omi untuk Mac';

  @override
  String get referralProgram => 'Program Rujukan';

  @override
  String get signOut => 'Keluar';

  @override
  String get appAndDeviceCopied => 'Detail aplikasi dan perangkat disalin';

  @override
  String get wrapped2025 => 'Rangkuman 2025';

  @override
  String get yourPrivacyYourControl => 'Privasi Anda, Kontrol Anda';

  @override
  String get learnMore => 'Pelajari lebih lanjut…';

  @override
  String get dataProtectionLevel => 'Tingkat Perlindungan Data';

  @override
  String get appAccess => 'Akses Aplikasi';

  @override
  String get appAccessDesc => 'Aplikasi berikut dapat mengakses data Anda. Ketuk aplikasi untuk mengelola izinnya.';

  @override
  String get noAppsExternalAccess => 'Tidak ada aplikasi terinstal yang memiliki akses eksternal ke data Anda.';

  @override
  String get deviceName => 'Nama Perangkat';

  @override
  String get deviceId => 'ID Perangkat';

  @override
  String get firmware => 'Firmware';

  @override
  String get sdCardSync => 'Sinkronisasi Kartu SD';

  @override
  String get hardwareRevision => 'Revisi Perangkat Keras';

  @override
  String get modelNumber => 'Nomor Model';

  @override
  String get manufacturer => 'Produsen';

  @override
  String get doubleTap => 'Ketuk Ganda';

  @override
  String get ledBrightness => 'Kecerahan LED';

  @override
  String get micGain => 'Penguatan Mikrofon';

  @override
  String get disconnect => 'Putuskan';

  @override
  String get forgetDevice => 'Lupakan Perangkat';

  @override
  String get chargingIssues => 'Masalah Pengisian Daya';

  @override
  String get disconnectDevice => 'Putuskan Koneksi Perangkat';

  @override
  String get unpairDevice => 'Putuskan Pemasangan Perangkat';

  @override
  String get unpairAndForget => 'Batalkan Pasangan dan Lupakan Perangkat';

  @override
  String get deviceDisconnectedMessage => 'Omi Anda telah terputus 😔';

  @override
  String get deviceUnpairedMessage =>
      'Perangkat diputuskan pemasangannya. Buka Pengaturan > Bluetooth dan lupakan perangkat untuk menyelesaikan pemutusan pemasangan.';

  @override
  String get unpairDialogTitle => 'Batalkan Pasangan Perangkat';

  @override
  String get unpairDialogMessage =>
      'Ini akan membatalkan pasangan perangkat sehingga dapat dihubungkan ke ponsel lain. Anda perlu pergi ke Pengaturan > Bluetooth dan melupakan perangkat untuk menyelesaikan proses.';

  @override
  String get deviceLastKnownLocation => 'Lokasi terakhir yang diketahui';

  @override
  String get deviceApproximateLocation => 'Perkiraan lokasi terakhir';

  @override
  String deviceLastSeenWhen(String when) {
    return 'Terakhir terlihat $when';
  }

  @override
  String get deviceLastSeenJustNow => 'Terakhir terlihat baru saja';

  @override
  String deviceLocationSavedWhen(String when) {
    return 'Lokasi disimpan $when, sebelum terputus';
  }

  @override
  String get openInMaps => 'Buka di Maps';

  @override
  String get deviceSaveLastLocation => 'Simpan Lokasi Terakhir';

  @override
  String get deviceSaveLastLocationDesc =>
      'Izinkan akses lokasi untuk melihat di mana perangkat Anda terputus berikutnya.';

  @override
  String get deviceNotConnected => 'Perangkat Tidak Terhubung';

  @override
  String get connectDeviceMessage =>
      'Hubungkan perangkat Omi Anda untuk mengakses\npengaturan dan kustomisasi perangkat';

  @override
  String get deviceInfoSection => 'Informasi Perangkat';

  @override
  String get customizationSection => 'Kustomisasi';

  @override
  String get hardwareSection => 'Perangkat Keras';

  @override
  String get v2Undetected => 'Sinkronisasi Offline Tidak Tersedia';

  @override
  String get v2UndetectedMessage =>
      'Sinkronisasi Offline memerlukan perangkat Omi yang terhubung dengan penyimpanan kartu SD. Perangkat Anda saat ini tidak mendukungnya.';

  @override
  String get endConversation => 'Akhiri Percakapan';

  @override
  String get pauseResume => 'Jeda/Lanjutkan';

  @override
  String get starConversation => 'Beri Bintang Percakapan';

  @override
  String get doubleTapAction => 'Aksi Ketuk Ganda';

  @override
  String get endAndProcess => 'Akhiri & Proses Percakapan';

  @override
  String get pauseResumeRecording => 'Jeda/Lanjutkan Perekaman';

  @override
  String get starOngoing => 'Beri Bintang Percakapan yang Sedang Berlangsung';

  @override
  String get off => 'Nonaktif';

  @override
  String get max => 'Maksimal';

  @override
  String get mute => 'Bisukan';

  @override
  String get quiet => 'Pelan';

  @override
  String get normal => 'Normal';

  @override
  String get high => 'Tinggi';

  @override
  String get micGainDescMuted => 'Mikrofon dibisukan';

  @override
  String get micGainDescLow => 'Sangat pelan - untuk lingkungan bising';

  @override
  String get micGainDescModerate => 'Pelan - untuk kebisingan sedang';

  @override
  String get micGainDescNeutral => 'Netral - perekaman seimbang';

  @override
  String get micGainDescSlightlyBoosted => 'Sedikit ditingkatkan - penggunaan normal';

  @override
  String get micGainDescBoosted => 'Ditingkatkan - untuk lingkungan sunyi';

  @override
  String get micGainDescHigh => 'Tinggi - untuk suara jauh atau lembut';

  @override
  String get micGainDescVeryHigh => 'Sangat tinggi - untuk sumber sangat sunyi';

  @override
  String get micGainDescMax => 'Maksimum - gunakan dengan hati-hati';

  @override
  String get developerSettingsTitle => 'Pengaturan Pengembang';

  @override
  String get saving => 'Menyimpan…';

  @override
  String get beta => 'BETA';

  @override
  String get transcription => 'Transkripsi';

  @override
  String get conversationTimeout => 'Waktu Tunggu Percakapan';

  @override
  String get conversationTimeoutConfig => 'Berapa lama Omi menunggu dalam diam sebelum mengakhiri percakapan';

  @override
  String get importData => 'Impor Data';

  @override
  String get debugDiagnostics => 'Debug & Diagnostik';

  @override
  String get endpointUrl => 'URL Endpoint';

  @override
  String get noApiKeys => 'Belum ada kunci API';

  @override
  String get createKeyToStart => 'Buat kunci untuk memulai';

  @override
  String get createKey => 'Buat Kunci';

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
  String get allTime => 'Sepanjang Waktu';

  @override
  String get noActivityYet => 'Belum Ada Aktivitas';

  @override
  String get startConversationToSeeInsights =>
      'Mulai percakapan dengan Omi\nuntuk melihat wawasan penggunaan Anda di sini.';

  @override
  String get listening => 'Mendengarkan';

  @override
  String get listeningSubtitle => 'Total waktu Omi mendengarkan secara aktif.';

  @override
  String get understanding => 'Memahami';

  @override
  String get providing => 'Memberikan';

  @override
  String get providingSubtitle => 'Tugas dan catatan, ditangkap secara otomatis.';

  @override
  String get remembering => 'Mengingat';

  @override
  String get unlimitedPlan => 'Omi Pro';

  @override
  String get managePlan => 'Kelola Paket';

  @override
  String cancelAtPeriodEnd(String date) {
    return 'Paket Anda akan dibatalkan pada $date.';
  }

  @override
  String get basicPlan => 'Paket Gratis';

  @override
  String usageLimitMessage(String used, int limit) {
    return '$used dari $limit menit terpakai';
  }

  @override
  String get upgrade => 'Tingkatkan';

  @override
  String get upgradeToUnlimited => 'Tingkatkan ke Omi Pro';

  @override
  String basicPlanDesc(int limit) {
    return 'Paket Anda mencakup $limit menit gratis per bulan. Tingkatkan untuk tanpa batas.';
  }

  @override
  String get shareStatsMessage => 'Membagikan statistik Omi saya! (omi.me - asisten AI yang selalu aktif)';

  @override
  String get sharePeriodToday => 'Hari ini, Omi telah:';

  @override
  String get sharePeriodMonth => 'Bulan ini, Omi telah:';

  @override
  String get sharePeriodYear => 'Tahun ini, Omi telah:';

  @override
  String get sharePeriodAllTime => 'Sejauh ini, Omi telah:';

  @override
  String shareStatsListened(String minutes) {
    return '🎧 Mendengarkan selama $minutes menit';
  }

  @override
  String shareStatsWords(String words) {
    return '🧠 Memahami $words kata';
  }

  @override
  String shareStatsInsights(String count) {
    return '✨ Memberikan $count wawasan';
  }

  @override
  String shareStatsMemories(String count) {
    return '📚 Mengingat $count memori';
  }

  @override
  String get debugLogs => 'Log Debug';

  @override
  String get debugLogsAutoDelete => 'Otomatis dihapus setelah 3 hari.';

  @override
  String get noLogFilesFound => 'File log tidak ditemukan.';

  @override
  String get omiDebugLog => 'Log debug Omi';

  @override
  String get logShared => 'Log dibagikan';

  @override
  String get selectLogFile => 'Pilih File Log';

  @override
  String get shareLogs => 'Bagikan Log';

  @override
  String get debugLogCleared => 'Log debug dibersihkan';

  @override
  String get exportStarted => 'Ekspor dimulai. Ini mungkin memakan waktu beberapa detik…';

  @override
  String get exportAllData => 'Ekspor Semua Data';

  @override
  String get exportDataDesc => 'Ekspor percakapan ke file JSON';

  @override
  String get exportedConversations => 'Percakapan yang Diekspor dari Omi';

  @override
  String get exportShared => 'Ekspor dibagikan';

  @override
  String get deleteKnowledgeGraphTitle => 'Hapus Grafik Pengetahuan?';

  @override
  String get knowledgeGraphDeleted => 'Grafik pengetahuan dihapus';

  @override
  String deleteGraphFailed(String error) {
    return 'Gagal menghapus grafik: $error';
  }

  @override
  String get deleteKnowledgeGraph => 'Hapus Grafik Pengetahuan';

  @override
  String get mcp => 'MCP';

  @override
  String get mcpServer => 'Server MCP';

  @override
  String get mcpServerDesc => 'Hubungkan asisten AI ke data Anda';

  @override
  String get serverUrl => 'URL Server';

  @override
  String get urlCopied => 'URL disalin';

  @override
  String get apiKeyAuth => 'Autentikasi Kunci API';

  @override
  String get header => 'Header';

  @override
  String get authorizationBearer => 'Authorization: Bearer <key>';

  @override
  String get oauth => 'OAuth';

  @override
  String get clientId => 'ID Klien';

  @override
  String get clientSecret => 'Rahasia Klien';

  @override
  String get useMcpApiKey => 'Gunakan kunci API MCP Anda';

  @override
  String get webhooks => 'Webhook';

  @override
  String get conversationEvents => 'Acara Percakapan';

  @override
  String get newConversationCreated => 'Percakapan baru dibuat';

  @override
  String get realtimeTranscript => 'Transkrip Waktu Nyata';

  @override
  String get transcriptReceived => 'Transkrip diterima';

  @override
  String get audioBytes => 'Byte Audio';

  @override
  String get audioDataReceived => 'Data audio diterima';

  @override
  String get intervalSeconds => 'Interval (detik)';

  @override
  String get daySummary => 'Ringkasan Hari';

  @override
  String get summaryGenerated => 'Ringkasan dibuat';

  @override
  String get claudeDesktop => 'Claude Desktop';

  @override
  String get copyConfig => 'Salin Konfigurasi';

  @override
  String get configCopied => 'Konfigurasi disalin ke clipboard';

  @override
  String get listeningMins => 'Mendengarkan (menit)';

  @override
  String get understandingWords => 'Memahami (kata)';

  @override
  String get insights => 'Wawasan';

  @override
  String get memories => 'Kenangan';

  @override
  String minsUsedThisMonth(String used, int limit) {
    return '$used dari $limit menit terpakai bulan ini';
  }

  @override
  String get visibility => 'Visibilitas';

  @override
  String get visibilitySubtitle => 'Kontrol percakapan mana yang muncul di daftar Anda';

  @override
  String get showShortConversations => 'Tampilkan Percakapan Pendek';

  @override
  String get showShortConversationsDesc => 'Tampilkan percakapan yang lebih pendek dari ambang batas';

  @override
  String get showDiscardedConversations => 'Tampilkan Percakapan yang Difilter';

  @override
  String get showDiscardedConversationsDesc =>
      'Menyertakan percakapan yang difilter dan percakapan dari kebisingan latar belakang di Beranda';

  @override
  String get shortConversationThreshold => 'Ambang Percakapan Pendek';

  @override
  String get shortConversationThresholdSubtitle =>
      'Percakapan yang lebih pendek dari ini akan disembunyikan kecuali diaktifkan di atas';

  @override
  String get durationThreshold => 'Ambang Durasi';

  @override
  String get durationThresholdDesc => 'Sembunyikan percakapan yang lebih pendek dari ini';

  @override
  String minLabel(int count) {
    return '$count menit';
  }

  @override
  String get customVocabularyTitle => 'Kosakata Kustom';

  @override
  String get addWords => 'Tambah Kata';

  @override
  String get addWordsDesc => 'Nama, istilah, atau kata yang tidak umum';

  @override
  String get vocabularyHint => 'Omi, Callie, OpenAI';

  @override
  String get connect => 'Hubungkan';

  @override
  String get comingSoon => 'Segera Hadir';

  @override
  String get integrationsFooter => 'Hubungkan aplikasi Anda untuk melihat data dan metrik dalam obrolan.';

  @override
  String get completeAuthInBrowser =>
      'Silakan selesaikan autentikasi di browser Anda. Setelah selesai, kembali ke aplikasi.';

  @override
  String failedToStartAuth(String appName) {
    return 'Gagal memulai autentikasi $appName';
  }

  @override
  String disconnectAppTitle(String appName) {
    return 'Putuskan $appName?';
  }

  @override
  String disconnectAppMessage(String appName) {
    return 'Anda dapat menghubungkan kembali $appName kapan saja.';
  }

  @override
  String disconnectedFrom(String appName) {
    return 'Terputus dari $appName';
  }

  @override
  String get failedToDisconnect => 'Gagal memutuskan';

  @override
  String connectTo(String appName) {
    return 'Hubungkan ke $appName';
  }

  @override
  String authAccessMessage(String appName) {
    return 'Anda perlu mengizinkan Omi untuk mengakses data $appName Anda. Ini akan membuka browser Anda untuk autentikasi.';
  }

  @override
  String get continueAction => 'Lanjutkan';

  @override
  String get languageTitle => 'Bahasa';

  @override
  String get primaryLanguage => 'Bahasa Utama';

  @override
  String get automaticTranslation => 'Terjemahan Otomatis';

  @override
  String get detectLanguages => 'Deteksi 10+ bahasa';

  @override
  String get authorizeSavingRecordings => 'Izinkan Menyimpan Rekaman';

  @override
  String get thanksForAuthorizing => 'Terima kasih telah mengizinkan!';

  @override
  String get needYourPermission => 'Kami memerlukan izin Anda';

  @override
  String get alreadyGavePermission =>
      'Anda sudah memberi kami izin untuk menyimpan rekaman Anda. Berikut pengingat mengapa kami membutuhkannya:';

  @override
  String get wouldLikePermission => 'Kami ingin izin Anda untuk menyimpan rekaman suara Anda. Berikut alasannya:';

  @override
  String get improveSpeechProfile => 'Tingkatkan Profil Suara Anda';

  @override
  String get improveSpeechProfileDesc =>
      'Kami menggunakan rekaman untuk melatih dan meningkatkan profil suara pribadi Anda lebih lanjut.';

  @override
  String get trainFamilyProfiles => 'Latih Profil untuk Teman dan Keluarga';

  @override
  String get trainFamilyProfilesDesc =>
      'Rekaman Anda membantu kami mengenali dan membuat profil untuk teman dan keluarga Anda.';

  @override
  String get enhanceTranscriptAccuracy => 'Tingkatkan Akurasi Transkrip';

  @override
  String get legalNotice =>
      'Pemberitahuan Hukum: Legalitas merekam dan menyimpan data suara dapat bervariasi tergantung pada lokasi Anda dan bagaimana Anda menggunakan fitur ini. Ini adalah tanggung jawab Anda untuk memastikan kepatuhan terhadap hukum dan peraturan lokal.';

  @override
  String get alreadyAuthorized => 'Sudah Diizinkan';

  @override
  String get authorize => 'Izinkan';

  @override
  String get revokeAuthorization => 'Cabut Izin';

  @override
  String get authorizationSuccessful => 'Otorisasi berhasil!';

  @override
  String get failedToAuthorize => 'Gagal mengotorisasi. Silakan coba lagi.';

  @override
  String get authorizationRevoked => 'Otorisasi dicabut.';

  @override
  String get recordingsDeleted => 'Rekaman dihapus.';

  @override
  String get failedToRevoke => 'Gagal mencabut otorisasi. Silakan coba lagi.';

  @override
  String get permissionRevokedTitle => 'Izin Dicabut';

  @override
  String get permissionRevokedMessage => 'Apakah Anda ingin kami menghapus semua rekaman Anda yang ada juga?';

  @override
  String get yes => 'Ya';

  @override
  String get editName => 'Edit nama';

  @override
  String get howShouldOmiCallYou => 'Bagaimana Omi harus memanggil Anda?';

  @override
  String get enterYourName => 'Masukkan nama Anda';

  @override
  String get nameCannotBeEmpty => 'Nama tidak boleh kosong';

  @override
  String get nameUpdatedSuccessfully => 'Nama berhasil diperbarui!';

  @override
  String calendarReadSelectionHelp(String calendar) {
    return 'Baca kalender yang dipilih. Acara baru menggunakan $calendar.';
  }

  @override
  String get calendarSettings => 'Pengaturan kalender';

  @override
  String get calendarProviders => 'Penyedia Kalender';

  @override
  String get macOsCalendar => 'Kalender macOS';

  @override
  String get connectMacOsCalendar => 'Hubungkan kalender macOS lokal Anda';

  @override
  String get googleCalendar => 'Google Calendar';

  @override
  String get syncGoogleAccount => 'Sinkronkan dengan akun Google Anda';

  @override
  String get showMeetingsMenuBar => 'Tampilkan rapat mendatang di bilah menu';

  @override
  String get showMeetingsMenuBarDesc => 'Tampilkan rapat berikutnya dan waktu hingga dimulai di bilah menu macOS';

  @override
  String get showEventsNoParticipants => 'Tampilkan acara tanpa peserta';

  @override
  String get showEventsNoParticipantsDesc =>
      'Saat diaktifkan, Coming Up menampilkan acara tanpa peserta atau tautan video.';

  @override
  String get yourMeetings => 'Rapat Anda';

  @override
  String get refresh => 'Segarkan';

  @override
  String get noUpcomingMeetings => 'Tidak ada pertemuan mendatang';

  @override
  String get checkingNextDays => 'Memeriksa 30 hari ke depan';

  @override
  String get tomorrow => 'Besok';

  @override
  String get googleCalendarComingSoon => 'Integrasi Google Calendar segera hadir!';

  @override
  String connectedAsUser(String userId) {
    return 'Terhubung sebagai pengguna: $userId';
  }

  @override
  String get defaultWorkspace => 'Ruang Kerja Default';

  @override
  String get tasksCreatedInWorkspace => 'Tugas akan dibuat di ruang kerja ini';

  @override
  String get defaultProjectOptional => 'Proyek Default (Opsional)';

  @override
  String get leaveUnselectedTasks => 'Biarkan tidak dipilih untuk membuat tugas tanpa proyek';

  @override
  String get noProjectsInWorkspace => 'Tidak ada proyek ditemukan di ruang kerja ini';

  @override
  String get conversationTimeoutDesc =>
      'Pilih berapa lama menunggu dalam keheningan sebelum otomatis mengakhiri percakapan:';

  @override
  String get timeout2Minutes => '2 menit';

  @override
  String get timeout2MinutesDesc => 'Akhiri percakapan setelah 2 menit keheningan';

  @override
  String get timeout5Minutes => '5 menit';

  @override
  String get timeout5MinutesDesc => 'Akhiri percakapan setelah 5 menit keheningan';

  @override
  String get timeout10Minutes => '10 menit';

  @override
  String get timeout10MinutesDesc => 'Akhiri percakapan setelah 10 menit keheningan';

  @override
  String get timeout30Minutes => '30 menit';

  @override
  String get timeout30MinutesDesc => 'Akhiri percakapan setelah 30 menit keheningan';

  @override
  String get timeout4Hours => '4 jam';

  @override
  String get timeout4HoursDesc => 'Akhiri percakapan setelah 4 jam keheningan';

  @override
  String get conversationEndAfterHours => 'Percakapan sekarang akan berakhir setelah 4 jam keheningan';

  @override
  String conversationEndAfterMinutes(int minutes) {
    return 'Percakapan sekarang akan berakhir setelah $minutes menit keheningan';
  }

  @override
  String get tellUsPrimaryLanguage => 'Beri tahu kami bahasa utama Anda';

  @override
  String get languageForTranscription => 'Omi menggunakan bahasa ini untuk transkripsi, ringkasan, dan kenangan.';

  @override
  String get singleLanguageModeInfo =>
      'Mode Bahasa Tunggal diaktifkan. Terjemahan dinonaktifkan untuk akurasi yang lebih tinggi.';

  @override
  String get searchLanguageHint => 'Cari bahasa berdasarkan nama atau kode';

  @override
  String get noLanguagesFound => 'Tidak ada bahasa yang ditemukan';

  @override
  String get skip => 'Lewati';

  @override
  String languageSetTo(String language) {
    return 'Bahasa diatur ke $language';
  }

  @override
  String get failedToSetLanguage => 'Gagal mengatur bahasa';

  @override
  String appSettings(String appName) {
    return 'Pengaturan $appName';
  }

  @override
  String disconnectFromApp(String appName) {
    return 'Putuskan dari $appName?';
  }

  @override
  String disconnectFromAppDesc(String appName) {
    return 'Ini akan menghapus autentikasi $appName Anda. Anda perlu menyambung kembali untuk menggunakannya lagi.';
  }

  @override
  String connectedToApp(String appName) {
    return 'Terhubung ke $appName';
  }

  @override
  String get account => 'Akun';

  @override
  String actionItemsSyncedTo(String appName) {
    return 'Tugas Anda akan disinkronkan ke akun $appName Anda';
  }

  @override
  String get defaultSpace => 'Ruang Default';

  @override
  String get selectSpaceInWorkspace => 'Pilih ruang di ruang kerja Anda';

  @override
  String get noSpacesInWorkspace => 'Tidak ada ruang ditemukan di ruang kerja ini';

  @override
  String get defaultList => 'Daftar Default';

  @override
  String get tasksAddedToList => 'Tugas akan ditambahkan ke daftar ini';

  @override
  String get noListsInSpace => 'Tidak ada daftar ditemukan di ruang ini';

  @override
  String failedToLoadRepos(String error) {
    return 'Gagal memuat repositori: $error';
  }

  @override
  String get defaultRepoSaved => 'Repositori default disimpan';

  @override
  String get failedToSaveDefaultRepo => 'Gagal menyimpan repositori default';

  @override
  String get defaultRepository => 'Repositori Default';

  @override
  String get selectDefaultRepoDesc =>
      'Pilih repositori default untuk membuat issue. Anda masih dapat menentukan repositori yang berbeda saat membuat issue.';

  @override
  String get noReposFound => 'Tidak ada repositori ditemukan';

  @override
  String get private => 'Privat';

  @override
  String updatedDate(String date) {
    return 'Diperbarui $date';
  }

  @override
  String get yesterday => 'Kemarin';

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
  String get issuesCreatedInRepo => 'Issue akan dibuat di repositori default Anda';

  @override
  String get taskIntegrations => 'Integrasi Tugas';

  @override
  String get configureSettings => 'Konfigurasi Pengaturan';

  @override
  String get completeAuthBrowser =>
      'Silakan selesaikan autentikasi di browser Anda. Setelah selesai, kembali ke aplikasi.';

  @override
  String failedToStartAppAuth(String appName) {
    return 'Gagal memulai autentikasi $appName';
  }

  @override
  String connectToAppTitle(String appName) {
    return 'Hubungkan ke $appName';
  }

  @override
  String authorizeOmiForTasks(String appName) {
    return 'Anda perlu mengizinkan Omi untuk membuat tugas di akun $appName Anda. Ini akan membuka browser Anda untuk autentikasi.';
  }

  @override
  String get continueButton => 'Lanjutkan';

  @override
  String appIntegration(String appName) {
    return 'Integrasi $appName';
  }

  @override
  String integrationComingSoon(String appName) {
    return '$appName belum didukung.';
  }

  @override
  String get gotIt => 'Mengerti';

  @override
  String get tasksExportedOneApp => 'Tugas dapat diekspor ke satu aplikasi pada satu waktu.';

  @override
  String get completeYourUpgrade => 'Selesaikan Peningkatan Anda';

  @override
  String get importConfiguration => 'Impor Konfigurasi';

  @override
  String get exportConfiguration => 'Ekspor konfigurasi';

  @override
  String get bringYourOwn => 'Bawa sendiri';

  @override
  String get payYourSttProvider => 'Gratis di Omi. Kamu membayar penyedia transkripsi secara langsung.';

  @override
  String get omiUnlimited => 'Omi Unlimited';

  @override
  String get hostRequired => 'Host diperlukan';

  @override
  String get validPortRequired => 'Port yang valid diperlukan';

  @override
  String get validWebsocketUrlRequired => 'URL WebSocket yang valid diperlukan (wss://)';

  @override
  String get apiUrlRequired => 'URL API diperlukan';

  @override
  String get apiKeyRequired => 'Kunci API diperlukan';

  @override
  String get invalidJsonConfig => 'Konfigurasi JSON tidak valid';

  @override
  String errorSaving(String error) {
    return 'Kesalahan menyimpan: $error';
  }

  @override
  String get configCopiedToClipboard => 'Konfigurasi disalin ke clipboard';

  @override
  String get pasteJsonConfig => 'Tempel konfigurasi JSON Anda di bawah ini:';

  @override
  String get addApiKeyAfterImport => 'Anda perlu menambahkan kunci API Anda sendiri setelah mengimpor';

  @override
  String get paste => 'Tempel';

  @override
  String get import => 'Impor';

  @override
  String get invalidProviderInConfig => 'Penyedia tidak valid dalam konfigurasi';

  @override
  String importedConfig(String providerName) {
    return 'Konfigurasi $providerName diimpor';
  }

  @override
  String invalidJson(String error) {
    return 'JSON tidak valid: $error';
  }

  @override
  String get provider => 'Penyedia';

  @override
  String get live => 'Langsung';

  @override
  String get onDevice => 'Di Perangkat';

  @override
  String get apiUrl => 'URL API';

  @override
  String get enterSttHttpEndpoint => 'Masukkan endpoint HTTP STT Anda';

  @override
  String get websocketUrl => 'URL WebSocket';

  @override
  String get enterLiveSttWebsocket => 'Masukkan endpoint WebSocket STT langsung Anda';

  @override
  String get apiKey => 'Kunci API';

  @override
  String get enterApiKey => 'Masukkan kunci API Anda';

  @override
  String get storedLocallyNeverShared => 'Kunci API disimpan di ponsel ini dan dikirim ke penyedia transkripsi Anda.';

  @override
  String get host => 'Host';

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
  String get modified => 'Dimodifikasi';

  @override
  String get resetRequestConfig => 'Setel ulang konfigurasi permintaan ke default';

  @override
  String get logs => 'Log';

  @override
  String get logsCopied => 'Log disalin';

  @override
  String get noLogsYet => 'Belum ada log. Rekam sesuatu untuk melihat permintaan ke penyedia transkripsi.';

  @override
  String deviceUsesCodec(String device, String reason) {
    return '$device merekam dalam format yang tidak bisa dibaca penyedia ini ($reason), jadi transkripsi Omi yang akan digunakan.';
  }

  @override
  String get omiTranscription => 'Transkripsi Omi';

  @override
  String get instantSpeakerLabels => 'Label pembicara instan';

  @override
  String get languageTranslation => 'Terjemahan 100+ bahasa';

  @override
  String get autoLanguageDetection => 'Deteksi bahasa otomatis';

  @override
  String get saveChanges => 'Simpan Perubahan';

  @override
  String get resetToDefault => 'Atur ulang ke default';

  @override
  String get viewTemplate => 'Lihat Template';

  @override
  String get trySomethingLike => 'Coba sesuatu seperti…';

  @override
  String get tryIt => 'Coba';

  @override
  String get creatingPlan => 'Membuat rencana';

  @override
  String get developingLogic => 'Mengembangkan logika';

  @override
  String get designingApp => 'Mendesain aplikasi';

  @override
  String get generatingIconStep => 'Menghasilkan ikon';

  @override
  String get finalTouches => 'Sentuhan akhir';

  @override
  String get processing => 'Memproses';

  @override
  String get features => 'Fitur';

  @override
  String get creatingYourApp => 'Membuat aplikasi Anda…';

  @override
  String get generatingIcon => 'Menghasilkan ikon…';

  @override
  String get whatShouldWeMake => 'Apa yang harus kita buat?';

  @override
  String get appName => 'App Name';

  @override
  String get description => 'Deskripsi';

  @override
  String get publicLabel => 'Publik';

  @override
  String get privateLabel => 'Pribadi';

  @override
  String get free => 'Gratis';

  @override
  String get perMonth => '/ Bulan';

  @override
  String get tailoredConversationSummaries => 'Ringkasan Percakapan yang Disesuaikan';

  @override
  String get customChatbotPersonality => 'Kepribadian Chatbot Kustom';

  @override
  String get makePublic => 'Jadikan Publik';

  @override
  String get anyoneCanDiscover => 'Siapa saja dapat menemukan aplikasi Anda';

  @override
  String get onlyYouCanUse => 'Hanya Anda yang dapat menggunakan aplikasi ini';

  @override
  String get paidApp => 'Aplikasi berbayar';

  @override
  String get usersPayToUse => 'Pengguna membayar untuk menggunakan aplikasi Anda';

  @override
  String get freeForEveryone => 'Gratis untuk semua orang';

  @override
  String get perMonthLabel => '/ bulan';

  @override
  String get creating => 'Membuat…';

  @override
  String get createApp => 'Buat Aplikasi';

  @override
  String get searchingForDevices => 'Mencari perangkat';

  @override
  String devicesFoundNearby(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'perangkat',
      one: 'perangkat',
    );
    return '$count $_temp0 di sekitar Anda';
  }

  @override
  String get pairingSuccessful => 'Anda terhubung!';

  @override
  String errorConnectingAppleWatch(String error) {
    return 'Kesalahan menghubungkan ke Apple Watch: $error';
  }

  @override
  String get dontShowAgain => 'Jangan tampilkan lagi';

  @override
  String get iUnderstand => 'Saya Mengerti';

  @override
  String get enableBluetooth => 'Aktifkan Bluetooth';

  @override
  String get bluetoothNeeded =>
      'Omi membutuhkan Bluetooth untuk terhubung ke perangkat yang dapat dipakai Anda. Silakan aktifkan Bluetooth dan coba lagi.';

  @override
  String get contactSupport => 'Hubungi Dukungan?';

  @override
  String get connectLater => 'Hubungkan Nanti';

  @override
  String get grantPermissions => 'Berikan izin';

  @override
  String get backgroundActivity => 'Aktivitas latar belakang';

  @override
  String get backgroundActivityDesc =>
      'Omi dapat terus merekam saat layar Anda mati atau Anda menggunakan aplikasi lain.';

  @override
  String get locationAccess => 'Akses lokasi';

  @override
  String get locationAccessDesc => 'Agar Omi dapat mencatat di mana percakapan Anda terjadi.';

  @override
  String get notifications => 'Notifikasi';

  @override
  String get notificationsDesc =>
      'Agar Omi dapat mengirimkan ringkasan percakapan, pengingat tugas, dan balasan dari aplikasi Anda.';

  @override
  String get locationServiceDisabled => 'Layanan Lokasi Dinonaktifkan';

  @override
  String get locationServiceDisabledDesc => 'Layanan Lokasi nonaktif di perangkat ini. Aktifkan di Pengaturan.';

  @override
  String get backgroundLocationDenied => 'Akses Lokasi Latar Belakang Ditolak';

  @override
  String get backgroundLocationDeniedDesc =>
      'Silakan buka pengaturan perangkat dan atur izin lokasi ke \"Selalu Izinkan\"';

  @override
  String get lovingOmi => 'Menyukai Omi?';

  @override
  String get maybeLater => 'Mungkin nanti';

  @override
  String get speechProfileIntro => 'Omi perlu mempelajari tujuan dan suara Anda. Anda dapat memodifikasinya nanti.';

  @override
  String get getStarted => 'Mulai';

  @override
  String get allDone => 'Semua selesai!';

  @override
  String get skipThisQuestion => 'Lewati pertanyaan ini';

  @override
  String get skipForNow => 'Lewati untuk sekarang';

  @override
  String get connectionError => 'Kesalahan Koneksi';

  @override
  String get connectionErrorDesc => 'Gagal terhubung ke server. Silakan periksa koneksi internet Anda dan coba lagi.';

  @override
  String get invalidRecordingMultipleSpeakers => 'Rekaman tidak valid terdeteksi';

  @override
  String get multipleSpeakersDesc =>
      'Sepertinya ada beberapa pembicara dalam rekaman. Pastikan Anda berada di lokasi yang sunyi dan coba lagi.';

  @override
  String get discardedOnlyRecording => 'That recording was too short or empty to keep.';

  @override
  String get tooShortDesc => 'Tidak cukup ucapan terdeteksi. Silakan berbicara lebih banyak dan coba lagi.';

  @override
  String get invalidRecordingDesc => 'Pastikan Anda berbicara setidaknya selama 5 detik dan tidak lebih dari 90.';

  @override
  String get areYouThere => 'Apakah Anda di sana?';

  @override
  String get noSpeechDesc =>
      'Kami tidak dapat mendeteksi ucapan apa pun. Pastikan untuk berbicara setidaknya selama 10 detik dan tidak lebih dari 3 menit.';

  @override
  String get connectionLost => 'Koneksi Terputus';

  @override
  String get connectionLostDesc => 'Koneksi terputus. Silakan periksa koneksi internet Anda dan coba lagi.';

  @override
  String get tryAgain => 'Coba Lagi';

  @override
  String get connectOmiOmiGlass => 'Hubungkan Omi / OmiGlass';

  @override
  String get continueWithoutDevice => 'Lanjutkan Tanpa Perangkat';

  @override
  String get permissionsRequired => 'Izin diperlukan';

  @override
  String get permissionsRequiredDesc =>
      'Aplikasi ini memerlukan izin Bluetooth dan Lokasi agar berfungsi dengan baik. Silakan aktifkan di pengaturan.';

  @override
  String get openSettings => 'Buka Pengaturan';

  @override
  String get whatsYourName => 'Siapa nama Anda?';

  @override
  String get speakTranscribeSummarize => 'Anda bicara. Omi mencatat.';

  @override
  String get signInWithApple => 'Masuk dengan Apple';

  @override
  String get signInWithGoogle => 'Masuk dengan Google';

  @override
  String get byContinuingAgree => 'Dengan melanjutkan, Anda menyetujui ';

  @override
  String get termsOfUse => 'Ketentuan Penggunaan';

  @override
  String get omiYourAiCompanion => 'Omi – Pendamping AI Anda';

  @override
  String get captureEveryMoment => 'Omi merekam percakapanmu dan menulis\nringkasan serta tugas untukmu.';

  @override
  String get appleWatchSetup => 'Pengaturan Apple Watch';

  @override
  String get permissionRequestedExclaim => 'Kembali ke Apple Watch Anda';

  @override
  String get microphonePermission => 'Izinkan Omi mendengar Anda';

  @override
  String get permissionGrantedNow => 'Buka Omi di Apple Watch Anda, lalu ketuk Lanjutkan di sini.';

  @override
  String get needMicrophonePermission =>
      'Omi memerlukan akses mikrofon untuk merekam percakapan. Ketuk Lanjutkan, lalu pilih apakah ingin mengizinkan akses di iPhone Anda. Jika Omi tertutup di jam Anda, buka lagi.';

  @override
  String get grantPermissionButton => 'Lanjutkan';

  @override
  String get needHelp => 'Butuh Bantuan?';

  @override
  String get troubleshootingSteps =>
      'Instal dan buka Omi di jam Anda. Izinkan akses mikrofon jika Anda ingin merekam. Jika aplikasinya tertutup, buka lagi. Lalu ketuk Lanjutkan di iPhone Anda.';

  @override
  String get recordingStartedSuccessfully => 'Rekaman berhasil dimulai!';

  @override
  String get permissionNotGrantedYet =>
      'Omi masih memerlukan akses mikrofon. Periksa pengaturan Anda, lalu buka kembali Omi di jam Anda.';

  @override
  String get errorRequestingPermission => 'Kami tidak dapat meminta akses mikrofon. Coba lagi.';

  @override
  String get errorStartingRecording => 'Kami tidak dapat memeriksa koneksi Apple Watch Anda. Coba lagi.';

  @override
  String get selectPrimaryLanguage => 'Pilih bahasa utama Anda';

  @override
  String get languageBenefits =>
      'Omi akan menuliskan apa yang Anda katakan serta membuat ringkasan dan memori dalam bahasa ini.';

  @override
  String get whatsYourPrimaryLanguage => 'Apa bahasa utama Anda?';

  @override
  String get selectYourLanguage => 'Pilih bahasa Anda';

  @override
  String get actionItemsTitle => 'Tugas';

  @override
  String get actionItemsDescription => 'Ketuk untuk edit • Tekan lama untuk pilih • Geser untuk aksi';

  @override
  String get tabToDo => 'Harus Dilakukan';

  @override
  String get tabDone => 'Selesai';

  @override
  String get tabOld => 'Lama';

  @override
  String get emptyTodoMessage => '🎉 Semua selesai!\nTidak ada tugas tertunda';

  @override
  String get emptyDoneMessage => 'Belum ada item yang diselesaikan';

  @override
  String get emptyOldMessage => '✅ Tidak ada tugas lama';

  @override
  String get noItems => 'Tidak ada item';

  @override
  String get actionItemMarkedIncomplete => 'Tugas ditandai sebagai belum selesai';

  @override
  String get actionItemCompleted => 'Tugas selesai';

  @override
  String get deleteActionItemTitle => 'Hapus tugas';

  @override
  String get deleteActionItemMessage => 'Hapus tugas ini?';

  @override
  String get deleteSelectedItemsTitle => 'Hapus Item yang Dipilih';

  @override
  String deleteSelectedItemsMessage(int count, String s) {
    return 'Hapus $count tugas$s yang dipilih?';
  }

  @override
  String actionItemDeletedResult(String description) {
    return 'Tugas \"$description\" dihapus';
  }

  @override
  String itemsDeletedResult(int count, String s) {
    return '$count tugas$s dihapus';
  }

  @override
  String get failedToDeleteItem => 'Gagal menghapus tugas';

  @override
  String get failedToDeleteItems => 'Gagal menghapus item';

  @override
  String get failedToDeleteSomeItems => 'Gagal menghapus beberapa item';

  @override
  String get welcomeActionItemsTitle => 'Siap untuk Tugas';

  @override
  String get welcomeActionItemsDescription =>
      'AI Anda akan secara otomatis mengambil tugas dari percakapan Anda. Tugas akan muncul di sini saat dibuat.';

  @override
  String get autoExtractionFeature => 'Secara otomatis diekstrak dari percakapan';

  @override
  String get editSwipeFeature => 'Ketuk untuk edit, geser untuk selesaikan atau hapus';

  @override
  String itemsSelected(int count) {
    return '$count dipilih';
  }

  @override
  String get selectAll => 'Pilih semua';

  @override
  String get deleteSelected => 'Hapus yang dipilih';

  @override
  String get searchMemories => 'Cari kenangan';

  @override
  String get memoryDeleted => 'Memori Dihapus';

  @override
  String get memoryHistoryPartial => 'Sebagian riwayat memori tidak tersedia. Menampilkan riwayat yang sudah diterima.';

  @override
  String get memoryHistory => 'Riwayat';

  @override
  String get recordingWithYourPhone => 'Merekam dengan ponsel Anda';

  @override
  String get wrapUp => 'Selesaikan';

  @override
  String get recordingDiscarded => 'Rekaman dibuang';

  @override
  String get undo => 'Batalkan';

  @override
  String get noMemoriesYet => 'Belum ada kenangan';

  @override
  String get noAutoMemories => 'Belum ada memori yang diekstrak otomatis';

  @override
  String get noManualMemories => 'Belum ada memori manual';

  @override
  String get noMemoriesInCategories => 'Tidak ada memori dalam kategori ini';

  @override
  String get noMemoriesFound => 'Tidak ditemukan kenangan';

  @override
  String get addFirstMemory => 'Tambahkan memori pertama Anda';

  @override
  String get clearMemoryTitle => 'Hapus Memori Omi';

  @override
  String get clearMemoryMessage => 'Semua kenangan Anda akan dihapus. Tindakan ini tidak dapat dibatalkan.';

  @override
  String get clearMemoryButton => 'Hapus Memori';

  @override
  String get memoryClearedSuccess => 'Memori Omi tentang Anda telah dihapus';

  @override
  String get noMemoriesToDelete => 'Tidak ada memori untuk dihapus';

  @override
  String get createMemoryTooltip => 'Buat memori baru';

  @override
  String get createActionItemTooltip => 'Buat tugas baru';

  @override
  String get memoryManagement => 'Manajemen Memori';

  @override
  String get filterMemories => 'Filter Memori';

  @override
  String totalMemoriesCount(int count) {
    return 'Anda memiliki $count total memori';
  }

  @override
  String get publicMemories => 'Memori publik';

  @override
  String get privateMemories => 'Memori pribadi';

  @override
  String get makeAllPrivate => 'Jadikan Semua Memori Pribadi';

  @override
  String get makeAllPublic => 'Jadikan Semua Memori Publik';

  @override
  String get deleteAllMemories => 'Hapus Semua Memori';

  @override
  String get allMemoriesPrivateResult => 'Semua memori sekarang pribadi';

  @override
  String get allMemoriesPublicResult => 'Semua memori sekarang publik';

  @override
  String get newMemory => '✨ Memori Baru';

  @override
  String get editMemory => '✏️ Edit Memori';

  @override
  String get pinAsBaseline => 'Sematkan sebagai dasar';

  @override
  String get unpinAsBaseline => 'Lepas dari dasar';

  @override
  String get baselineMemory => 'Memori dasar';

  @override
  String get memoryContentHint => 'Aku lebih suka rapat di pagi hari.';

  @override
  String get failedToSaveMemory => 'Gagal menyimpan. Silakan periksa koneksi Anda.';

  @override
  String get saveMemory => 'Simpan Memori';

  @override
  String get retry => 'Coba lagi';

  @override
  String get createActionItem => 'Buat tugas';

  @override
  String get editActionItem => 'Edit tugas';

  @override
  String get actionItemDescriptionHint => 'Apa yang perlu dilakukan?';

  @override
  String get actionItemDescriptionEmpty => 'Deskripsi tugas tidak boleh kosong.';

  @override
  String get actionItemUpdated => 'Tugas diperbarui';

  @override
  String get failedToUpdateActionItem => 'Gagal memperbarui tugas';

  @override
  String get actionItemCreated => 'Tugas dibuat';

  @override
  String get failedToCreateActionItem => 'Gagal membuat tugas';

  @override
  String get dueDate => 'Tanggal jatuh tempo';

  @override
  String get time => 'Waktu';

  @override
  String get addDueDate => 'Tambahkan tenggat waktu';

  @override
  String get pressDoneToSave => 'Tekan selesai untuk menyimpan';

  @override
  String get pressDoneToCreate => 'Tekan selesai untuk membuat';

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
  String get actionItemDeleted => 'Tugas dihapus';

  @override
  String get failedToDeleteActionItem => 'Gagal menghapus tugas';

  @override
  String get deleteActionItemConfirmTitle => 'Hapus Tugas';

  @override
  String get deleteActionItemConfirmMessage => 'Hapus tugas ini?';

  @override
  String get appLanguage => 'Bahasa Aplikasi';

  @override
  String get appInterfaceSectionTitle => 'Antarmuka aplikasi';

  @override
  String get speechTranscriptionSectionTitle => 'Ucapan & transkripsi';

  @override
  String get languageSettingsHelperText =>
      'Bahasa Aplikasi mengubah menu dan tombol. Bahasa Utama memengaruhi cara rekaman Anda ditranskripsi.';

  @override
  String get translationNotice => 'Pemberitahuan Terjemahan';

  @override
  String get translationNoticeMessage =>
      'Omi menerjemahkan percakapan ke bahasa utama Anda. Perbarui kapan saja di Pengaturan → Profil.';

  @override
  String get pleaseCheckInternetConnection => 'Harap periksa koneksi internet Anda dan coba lagi';

  @override
  String get pleaseSelectReason => 'Harap pilih alasan';

  @override
  String get tellUsMoreWhatWentWrong => 'Beri tahu kami lebih lanjut tentang apa yang salah…';

  @override
  String get selectText => 'Pilih Teks';

  @override
  String maximumGoalsAllowed(int count) {
    return 'Maksimal $count tujuan diizinkan';
  }

  @override
  String get conversationCannotBeMerged => 'Percakapan ini tidak dapat digabung (terkunci atau sudah digabungkan)';

  @override
  String get pleaseEnterFolderName => 'Harap masukkan nama folder';

  @override
  String get failedToCreateFolder => 'Gagal membuat folder';

  @override
  String get failedToUpdateFolder => 'Gagal memperbarui folder';

  @override
  String get folderName => 'Nama folder';

  @override
  String get descriptionOptional => 'Deskripsi (opsional)';

  @override
  String get failedToDeleteFolder => 'Gagal menghapus folder';

  @override
  String get editFolder => 'Edit folder';

  @override
  String get deleteFolder => 'Hapus folder';

  @override
  String get transcriptCopiedToClipboard => 'Transkrip disalin ke papan klip';

  @override
  String get summaryCopiedToClipboard => 'Ringkasan disalin ke clipboard';

  @override
  String get conversationUrlCouldNotBeShared => 'URL percakapan tidak dapat dibagikan.';

  @override
  String get urlCopiedToClipboard => 'URL disalin ke papan klip';

  @override
  String get exportTranscript => 'Ekspor transkrip';

  @override
  String get exportSummary => 'Ekspor ringkasan';

  @override
  String get exportButton => 'Ekspor';

  @override
  String get actionItemsCopiedToClipboard => 'Tugas disalin ke papan klip';

  @override
  String get summarize => 'Ringkas';

  @override
  String get generateSummary => 'Buat Ringkasan';

  @override
  String get conversationNotFoundOrDeleted => 'Percakapan tidak ditemukan atau telah dihapus';

  @override
  String get deleteMemory => 'Hapus Memori';

  @override
  String get thisActionCannotBeUndone => 'Tindakan ini tidak dapat dibatalkan.';

  @override
  String memoriesCount(int count) {
    return '$count memori';
  }

  @override
  String get noMemoriesInCategory => 'Belum ada memori dalam kategori ini';

  @override
  String get addYourFirstMemory => 'Tambahkan kenangan pertama Anda';

  @override
  String get firmwareDisconnectUsb => 'Putuskan USB';

  @override
  String get firmwareUsbWarning => 'Koneksi USB selama pembaruan dapat merusak perangkat Anda.';

  @override
  String get firmwareBatteryRequirement => 'Baterai di atas 30%';

  @override
  String get firmwareEnsureBattery => 'Pastikan perangkat Anda memiliki baterai 30%.';

  @override
  String get firmwareStableConnection => 'Koneksi stabil';

  @override
  String get firmwareConnectWifi => 'Hubungkan ke WiFi atau seluler.';

  @override
  String failedToStartUpdate(String error) {
    return 'Gagal memulai pembaruan: $error';
  }

  @override
  String get beforeUpdateMakeSure => 'Sebelum memperbarui, pastikan:';

  @override
  String get confirmed => 'Dikonfirmasi!';

  @override
  String get release => 'Lepaskan';

  @override
  String get slideToUpdate => 'Geser untuk memperbarui';

  @override
  String copiedToClipboard(String title) {
    return '$title disalin ke papan klip';
  }

  @override
  String get batteryLevel => 'Level Baterai';

  @override
  String get charging => 'Mengisi daya';

  @override
  String get productUpdate => 'Pembaruan Produk';

  @override
  String get offline => 'Luring';

  @override
  String get available => 'Tersedia';

  @override
  String get unpairDeviceDialogTitle => 'Putuskan Pemasangan Perangkat';

  @override
  String get unpairDeviceDialogMessage =>
      'Ini akan memutuskan pemasangan perangkat agar dapat terhubung ke ponsel lain. Anda perlu membuka Pengaturan > Bluetooth dan melupakan perangkat untuk menyelesaikan prosesnya.';

  @override
  String get unpair => 'Putuskan Pemasangan';

  @override
  String get unpairAndForgetDevice => 'Putuskan Pemasangan dan Lupakan Perangkat';

  @override
  String get unknownDevice => 'Tidak dikenal';

  @override
  String get unknown => 'Tidak Dikenal';

  @override
  String get productName => 'Nama Produk';

  @override
  String get serialNumber => 'Nomor Seri';

  @override
  String get connected => 'Terhubung';

  @override
  String get privacyPolicyTitle => 'Kebijakan Privasi';

  @override
  String get omiSttProvider => 'Omi';

  @override
  String labelCopied(String label) {
    return '$label disalin';
  }

  @override
  String get noApiKeysYet => 'Belum ada kunci API. Buat satu untuk mengintegrasikan dengan aplikasi Anda.';

  @override
  String get createKeyToGetStarted => 'Buat kunci untuk memulai';

  @override
  String get setWhenConversationsAutoEnd => 'Berapa lama Omi menunggu dalam diam sebelum mengakhiri percakapan';

  @override
  String get importDataFromOtherSources => 'Impor data dari sumber lain';

  @override
  String get debugAndDiagnostics => 'Debug & Diagnostik';

  @override
  String get autoDeletesAfter3Days => 'Otomatis dihapus setelah 3 hari';

  @override
  String get helpsDiagnoseIssues => 'Membantu mendiagnosis masalah';

  @override
  String get exportStartedMessage => 'Ekspor dimulai. Ini mungkin memakan waktu beberapa detik…';

  @override
  String get exportConversationsToJson => 'Ekspor percakapan ke file JSON';

  @override
  String get knowledgeGraphDeletedSuccess => 'Graf pengetahuan berhasil dihapus';

  @override
  String failedToDeleteGraph(String error) {
    return 'Gagal menghapus graf: $error';
  }

  @override
  String get connectAiAssistantsToData => 'Hubungkan asisten AI ke data Anda';

  @override
  String get realTimeTranscript => 'Transkrip Real-time';

  @override
  String get experimental => 'Eksperimental';

  @override
  String get transcriptionDiagnostics => 'Diagnostik Transkripsi';

  @override
  String get detailedDiagnosticMessages => 'Pesan diagnostik terperinci';

  @override
  String get followUpQuestions => 'Pertanyaan Lanjutan';

  @override
  String get suggestQuestionsAfterConversations => 'Sarankan pertanyaan setelah percakapan';

  @override
  String get goalTracker => 'Pelacak Tujuan';

  @override
  String get trackPersonalGoalsOnHomepage => 'Lacak tujuan pribadi Anda di beranda';

  @override
  String get actionItemDescriptionCannotBeEmpty => 'Deskripsi tugas tidak boleh kosong';

  @override
  String get saved => 'Disimpan';

  @override
  String get overdue => 'Terlambat';

  @override
  String get failedToUpdateDueDate => 'Gagal memperbarui tanggal jatuh tempo';

  @override
  String get markIncomplete => 'Tandai belum selesai';

  @override
  String get editDueDate => 'Edit tanggal jatuh tempo';

  @override
  String get setDueDate => 'Tetapkan tanggal jatuh tempo';

  @override
  String get clearDueDate => 'Hapus tanggal jatuh tempo';

  @override
  String get failedToClearDueDate => 'Gagal menghapus tanggal jatuh tempo';

  @override
  String get mondayAbbr => 'Sen';

  @override
  String get tuesdayAbbr => 'Sel';

  @override
  String get wednesdayAbbr => 'Rab';

  @override
  String get thursdayAbbr => 'Kam';

  @override
  String get fridayAbbr => 'Jum';

  @override
  String get saturdayAbbr => 'Sab';

  @override
  String get sundayAbbr => 'Min';

  @override
  String get howDoesItWork => 'Bagaimana cara kerjanya?';

  @override
  String get sdCardSyncDescription => 'Sinkronisasi Kartu SD akan mengimpor kenangan Anda dari Kartu SD ke aplikasi';

  @override
  String get checksForAudioFiles => 'Memeriksa file audio di Kartu SD';

  @override
  String get omiSyncsAudioFiles => 'Omi kemudian menyinkronkan file audio dengan server';

  @override
  String get serverProcessesAudio => 'Server memproses file audio dan membuat kenangan';

  @override
  String get youreAllSet => 'Anda siap!';

  @override
  String get startUsingOmi => 'Mulai Menggunakan Omi';

  @override
  String get back => 'Kembali';

  @override
  String get keyboardShortcuts => 'Pintasan Keyboard';

  @override
  String get toggleControlBar => 'Alihkan Bilah Kontrol';

  @override
  String get pressKeys => 'Tekan tombol…';

  @override
  String get cmdRequired => '⌘ diperlukan';

  @override
  String get invalidKey => 'Tombol tidak valid';

  @override
  String get space => 'Spasi';

  @override
  String get search => 'Cari';

  @override
  String get searchPlaceholder => 'Cari';

  @override
  String get untitledConversation => 'Percakapan Tanpa Judul';

  @override
  String countRemaining(String count) {
    return '$count tersisa';
  }

  @override
  String get addGoal => 'Tambah Sasaran';

  @override
  String get editGoal => 'Edit Sasaran';

  @override
  String get icon => 'Ikon';

  @override
  String get goalTitle => 'Judul sasaran';

  @override
  String get current => 'Saat ini';

  @override
  String get target => 'Target';

  @override
  String get saveGoal => 'Simpan';

  @override
  String get goals => 'Sasaran';

  @override
  String get tapToAddGoal => 'Ketuk untuk menambahkan sasaran';

  @override
  String welcomeBack(String name) {
    return 'Selamat datang kembali, $name';
  }

  @override
  String get yourConversations => 'Percakapan Anda';

  @override
  String get reviewAndManageConversations => 'Tinjau dan kelola percakapan yang telah direkam';

  @override
  String get useMobileAppToCapture => 'Gunakan aplikasi seluler Anda untuk merekam audio';

  @override
  String get showAll => 'Tampilkan semua →';

  @override
  String get noTasksForToday =>
      'Tidak ada tugas untuk hari ini.\nTanyakan Omi untuk lebih banyak tugas atau buat secara manual.';

  @override
  String get dailyScore => 'SKOR HARIAN';

  @override
  String get searchResults => 'Hasil pencarian';

  @override
  String get actionItems => 'Tugas';

  @override
  String get tasksToday => 'Hari ini';

  @override
  String get tasksTomorrow => 'Besok';

  @override
  String get tasksNoDeadline => 'Tanpa tenggat';

  @override
  String get tasksLater => 'Nanti';

  @override
  String get loadingTasks => 'Memuat tugas…';

  @override
  String get tasks => 'Tugas';

  @override
  String get swipeTasksToIndent => 'Geser tugas untuk indentasi, seret antar kategori';

  @override
  String get create => 'Buat';

  @override
  String get noTasksYet => 'Belum ada tugas';

  @override
  String get tasksFromConversationsWillAppear =>
      'Tugas dari percakapan Anda akan muncul di sini.\nKlik Buat untuk menambahkan satu secara manual.';

  @override
  String get monthJan => 'Jan';

  @override
  String get monthFeb => 'Feb';

  @override
  String get monthMar => 'Mar';

  @override
  String get monthApr => 'Apr';

  @override
  String get monthMay => 'Mei';

  @override
  String get monthJun => 'Jun';

  @override
  String get monthJul => 'Jul';

  @override
  String get monthAug => 'Agu';

  @override
  String get monthSep => 'Sep';

  @override
  String get monthOct => 'Okt';

  @override
  String get monthNov => 'Nov';

  @override
  String get monthDec => 'Des';

  @override
  String get timePM => 'PM';

  @override
  String get timeAM => 'AM';

  @override
  String get actionItemUpdatedSuccessfully => 'Tugas berhasil diperbarui';

  @override
  String get actionItemCreatedSuccessfully => 'Tugas berhasil dibuat';

  @override
  String get actionItemDeletedSuccessfully => 'Tugas berhasil dihapus';

  @override
  String get deleteActionItem => 'Hapus tugas';

  @override
  String get deleteActionItemConfirmation => 'Hapus tugas ini? Tindakan ini tidak dapat dibatalkan.';

  @override
  String get enterActionItemDescription => 'Masukkan deskripsi tugas';

  @override
  String get markAsCompleted => 'Tandai sebagai selesai';

  @override
  String get setDueDateAndTime => 'Tetapkan tanggal dan waktu jatuh tempo';

  @override
  String get reloadingApps => 'Memuat ulang aplikasi…';

  @override
  String get loadingApps => 'Memuat aplikasi…';

  @override
  String get browseInstallCreateApps => 'Jelajahi, instal, dan buat aplikasi';

  @override
  String get all => 'All';

  @override
  String get open => 'Buka';

  @override
  String get install => 'Instal';

  @override
  String get noAppsAvailable => 'Tidak ada aplikasi tersedia';

  @override
  String get unableToLoadApps => 'Tidak dapat memuat aplikasi';

  @override
  String get tryAdjustingSearchTermsOrFilters => 'Coba sesuaikan kata kunci pencarian atau filter Anda';

  @override
  String get checkBackLaterForNewApps => 'Periksa kembali nanti untuk aplikasi baru';

  @override
  String get pleaseCheckInternetConnectionAndTryAgain => 'Silakan periksa koneksi internet Anda dan coba lagi';

  @override
  String get createNewApp => 'Buat Aplikasi Baru';

  @override
  String get buildSubmitCustomOmiApp => 'Bangun dan kirim aplikasi Omi kustom Anda';

  @override
  String get submittingYourApp => 'Mengirimkan aplikasi Anda…';

  @override
  String get preparingFormForYou => 'Menyiapkan formulir untuk Anda…';

  @override
  String get appDetails => 'Detail Aplikasi';

  @override
  String get paymentDetails => 'Detail Pembayaran';

  @override
  String get previewAndScreenshots => 'Pratinjau dan Tangkapan Layar';

  @override
  String get appCapabilities => 'Kemampuan Aplikasi';

  @override
  String get aiPrompts => 'Petunjuk AI';

  @override
  String get chatPrompt => 'Petunjuk Chat';

  @override
  String get chatPromptPlaceholder =>
      'Anda adalah aplikasi yang luar biasa, tugas Anda adalah merespons pertanyaan pengguna dan membuat mereka merasa baik…';

  @override
  String get conversationPrompt => 'Prompt Percakapan';

  @override
  String get conversationPromptPlaceholder =>
      'Anda adalah aplikasi yang luar biasa, Anda akan diberikan transkrip dan ringkasan percakapan…';

  @override
  String get notificationScopes => 'Cakupan Notifikasi';

  @override
  String get appPrivacyAndTerms => 'Privasi & Ketentuan Aplikasi';

  @override
  String get makeMyAppPublic => 'Buat aplikasi saya publik';

  @override
  String get submitAppTermsAgreement =>
      'Dengan mengirimkan aplikasi ini, saya menyetujui Ketentuan Layanan dan Kebijakan Privasi Omi AI';

  @override
  String get submitApp => 'Kirim Aplikasi';

  @override
  String get needHelpGettingStarted => 'Butuh bantuan untuk memulai?';

  @override
  String get clickHereForAppBuildingGuides => 'Klik di sini untuk panduan pembuatan aplikasi dan dokumentasi';

  @override
  String get submitAppQuestion => 'Kirim Aplikasi?';

  @override
  String get submitAppPublicDescription =>
      'Aplikasi Anda akan ditinjau dan dipublikasikan. Anda dapat mulai menggunakannya segera, bahkan selama peninjauan!';

  @override
  String get submitAppPrivateDescription =>
      'Aplikasi Anda akan ditinjau dan tersedia untuk Anda secara pribadi. Anda dapat mulai menggunakannya segera, bahkan selama peninjauan!';

  @override
  String get startEarning => 'Mulai Menghasilkan! 💰';

  @override
  String get connectStripeOrPayPal => 'Hubungkan Stripe atau PayPal untuk menerima pembayaran untuk aplikasi Anda.';

  @override
  String get connectNow => 'Hubungkan Sekarang';

  @override
  String get installsCount => 'Instalasi';

  @override
  String get uninstallApp => 'Copot Aplikasi';

  @override
  String get subscribe => 'Berlangganan';

  @override
  String get dataAccessNotice => 'Pemberitahuan Akses Data';

  @override
  String get dataAccessWarning =>
      'Aplikasi ini akan mengakses data Anda. Omi AI tidak bertanggung jawab atas bagaimana data Anda digunakan, dimodifikasi, atau dihapus oleh aplikasi ini';

  @override
  String get installApp => 'Instal Aplikasi';

  @override
  String get betaTesterNotice =>
      'Anda adalah penguji beta untuk aplikasi ini. Ini belum publik. Ini akan menjadi publik setelah disetujui.';

  @override
  String get appUnderReviewOwner =>
      'Aplikasi Anda sedang dalam peninjauan dan hanya terlihat oleh Anda. Ini akan menjadi publik setelah disetujui.';

  @override
  String get appRejectedNotice =>
      'Aplikasi Anda telah ditolak. Harap perbarui detail aplikasi dan kirim ulang untuk ditinjau.';

  @override
  String get setupSteps => 'Langkah Pengaturan';

  @override
  String get setupInstructions => 'Instruksi Pengaturan';

  @override
  String get integrationInstructions => 'Instruksi Integrasi';

  @override
  String get preview => 'Pratinjau';

  @override
  String get aboutTheApp => 'Tentang Aplikasi';

  @override
  String get chatPersonality => 'Kepribadian Chat';

  @override
  String get ratingsAndReviews => 'Peringkat & Ulasan';

  @override
  String get noRatings => 'tidak ada peringkat';

  @override
  String ratingsCount(String count) {
    return '$count+ peringkat';
  }

  @override
  String get errorActivatingApp => 'Kesalahan mengaktifkan aplikasi';

  @override
  String get integrationSetupRequired => 'Jika ini adalah aplikasi integrasi, pastikan pengaturan telah selesai.';

  @override
  String get installed => 'Terinstal';

  @override
  String get appIdLabel => 'ID Aplikasi';

  @override
  String get appNameLabel => 'Nama Aplikasi';

  @override
  String get appNamePlaceholder => 'Aplikasi Hebat Saya';

  @override
  String get pleaseEnterAppName => 'Harap masukkan nama aplikasi';

  @override
  String get categoryLabel => 'Kategori';

  @override
  String get selectCategory => 'Pilih Kategori';

  @override
  String get descriptionLabel => 'Deskripsi';

  @override
  String get appDescriptionPlaceholder =>
      'Aplikasi Hebat Saya adalah aplikasi luar biasa yang melakukan hal-hal menakjubkan. Ini adalah aplikasi terbaik!';

  @override
  String get pleaseProvideValidDescription => 'Harap berikan deskripsi yang valid';

  @override
  String get appPricingLabel => 'Harga Aplikasi';

  @override
  String get noneSelected => 'Tidak Ada yang Dipilih';

  @override
  String get appIdCopiedToClipboard => 'ID Aplikasi disalin ke clipboard';

  @override
  String get appCategoryModalTitle => 'Kategori Aplikasi';

  @override
  String get pricingFree => 'Gratis';

  @override
  String get pricingPaid => 'Berbayar';

  @override
  String get loadingCapabilities => 'Memuat kemampuan…';

  @override
  String get filterInstalled => 'Terpasang';

  @override
  String get filterMyApps => 'Aplikasi Saya';

  @override
  String get clearSelection => 'Hapus pilihan';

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
  String get filterCapabilities => 'Kemampuan';

  @override
  String get noNotificationScopesAvailable => 'Tidak ada cakupan notifikasi yang tersedia';

  @override
  String get popularApps => 'Aplikasi Populer';

  @override
  String get pleaseProvidePrompt => 'Harap berikan prompt';

  @override
  String chatWithAppName(String appName) {
    return 'Obrolan dengan $appName';
  }

  @override
  String get defaultAiAssistant => 'Asisten AI Default';

  @override
  String get readyToChat => '✨ Siap mengobrol!';

  @override
  String get connectionNeeded => '🌐 Koneksi diperlukan';

  @override
  String get checkInternetConnection => 'Silakan periksa koneksi internet Anda';

  @override
  String get wasThisHelpful => 'Apakah ini membantu?';

  @override
  String get thankYouForFeedback => 'Terima kasih atas tanggapan Anda!';

  @override
  String get maxFilesUploadError => 'Anda hanya dapat mengunggah 4 file sekaligus';

  @override
  String get attachedFiles => '📎 File Terlampir';

  @override
  String get takePhoto => 'Ambil Foto';

  @override
  String get captureWithCamera => 'Tangkap dengan kamera';

  @override
  String get selectImages => 'Pilih Gambar';

  @override
  String get chooseFromGallery => 'Pilih dari galeri';

  @override
  String get selectFile => 'Pilih File';

  @override
  String get chooseAnyFileType => 'Pilih jenis file apa saja';

  @override
  String get cannotReportOwnMessages => 'Anda tidak dapat melaporkan pesan Anda sendiri';

  @override
  String get messageReportedSuccessfully => '✅ Pesan berhasil dilaporkan';

  @override
  String get confirmReportMessage => 'Laporkan pesan ini?';

  @override
  String get selectChatAssistant => 'Pilih Asisten Obrolan';

  @override
  String get enableMoreApps => 'Aktifkan Lebih Banyak Aplikasi';

  @override
  String get chatCleared => 'Obrolan dibersihkan';

  @override
  String get clearChatTitle => 'Hapus Obrolan?';

  @override
  String get confirmClearChat => 'Hapus obrolan ini? Tindakan ini tidak dapat dibatalkan.';

  @override
  String get copy => 'Salin';

  @override
  String get share => 'Bagikan';

  @override
  String get report => 'Laporkan';

  @override
  String get microphonePermissionRequired => 'Izin mikrofon diperlukan untuk perekaman suara.';

  @override
  String get microphonePermissionDenied =>
      'Izin mikrofon ditolak. Harap berikan izin di Preferensi Sistem > Privasi & Keamanan > Mikrofon.';

  @override
  String failedToCheckMicrophonePermission(String error) {
    return 'Gagal memeriksa izin mikrofon: $error';
  }

  @override
  String get failedToTranscribeAudio => 'Gagal menyalin audio';

  @override
  String get transcribing => 'Menyalin…';

  @override
  String get discardedConversation => 'Percakapan dibuang';

  @override
  String get at => 'pada';

  @override
  String get from => 'dari';

  @override
  String get copied => 'Disalin';

  @override
  String get copyLink => 'Salin tautan';

  @override
  String get hideTranscript => 'Sembunyikan Transkrip';

  @override
  String get viewTranscript => 'Lihat Transkrip';

  @override
  String get conversationDetails => 'Detail Percakapan';

  @override
  String get transcript => 'Transkrip';

  @override
  String segmentsCount(int count) {
    return '$count segmen';
  }

  @override
  String get noTranscriptAvailable => 'Tidak Ada Transkrip Tersedia';

  @override
  String get noTranscriptMessage => 'Percakapan ini tidak memiliki transkrip.';

  @override
  String get conversationUrlCouldNotBeGenerated => 'URL percakapan tidak dapat dibuat.';

  @override
  String get failedToGenerateConversationLink => 'Gagal membuat tautan percakapan';

  @override
  String get failedToGenerateShareLink => 'Gagal membuat tautan berbagi';

  @override
  String get reloadingConversations => 'Memuat ulang percakapan…';

  @override
  String get user => 'Pengguna';

  @override
  String get starred => 'Berbintang';

  @override
  String get date => 'Tanggal';

  @override
  String get noResultsFound => 'Tidak ada hasil yang ditemukan';

  @override
  String get tryAdjustingSearchTerms => 'Coba sesuaikan istilah pencarian Anda';

  @override
  String get starConversationsToFindQuickly => 'Beri bintang pada percakapan untuk menemukannya dengan cepat di sini';

  @override
  String noConversationsOnDate(String date) {
    return 'Tidak ada percakapan pada $date';
  }

  @override
  String get trySelectingDifferentDate => 'Coba pilih tanggal yang berbeda';

  @override
  String get conversations => 'Percakapan';

  @override
  String get chat => 'Obrolan';

  @override
  String get actions => 'Tindakan';

  @override
  String get syncAvailable => 'Sinkronisasi Tersedia';

  @override
  String get referAFriend => 'Referensikan Teman';

  @override
  String get help => 'Bantuan';

  @override
  String get pro => 'Pro';

  @override
  String get upgradeToPro => 'Tingkatkan ke Omi Pro';

  @override
  String get getOmiDevice => 'Dapatkan Perangkat Omi';

  @override
  String get loadingMemories => 'Memuat kenangan…';

  @override
  String get allMemories => 'Semua kenangan';

  @override
  String get aboutYou => 'Tentang Anda';

  @override
  String get manual => 'Manual';

  @override
  String get loadingYourMemories => 'Memuat kenangan Anda…';

  @override
  String get createYourFirstMemory => 'Buat kenangan pertama Anda untuk memulai';

  @override
  String get tryAdjustingFilter => 'Coba sesuaikan pencarian atau filter Anda';

  @override
  String get whatWouldYouLikeToRemember => 'Apa yang ingin Anda ingat?';

  @override
  String get category => 'Kategori';

  @override
  String get public => 'Publik';

  @override
  String get transcriptEditLimitReached =>
      'Transkrip ini telah mencapai batas pengeditan. Perubahan Anda tidak disimpan.';

  @override
  String get failedToSaveCheckConnection => 'Gagal menyimpan. Silakan periksa koneksi Anda.';

  @override
  String get createMemory => 'Buat Memori';

  @override
  String get deleteMemoryConfirmation => 'Hapus kenangan ini? Tindakan ini tidak dapat dibatalkan.';

  @override
  String get makePrivate => 'Jadikan Privat';

  @override
  String get total => 'Total';

  @override
  String get makeAllMemoriesPrivate => 'Jadikan Semua Memori Privat';

  @override
  String get makeAllMemoriesPublic => 'Jadikan Semua Memori Publik';

  @override
  String get permanentlyRemoveAllMemories => 'Hapus permanen semua memori dari Omi';

  @override
  String get allMemoriesAreNowPrivate => 'Semua memori sekarang privat';

  @override
  String get allMemoriesAreNowPublic => 'Semua memori sekarang publik';

  @override
  String get clearOmisMemory => 'Hapus Memori Omi';

  @override
  String clearMemoryConfirmation(int count) {
    return 'Semua $count kenangan akan dihapus. Tindakan ini tidak dapat dibatalkan.';
  }

  @override
  String get omisMemoryCleared => 'Memori Omi tentang Anda telah dihapus';

  @override
  String get welcomeToOmi => 'Selamat datang di Omi';

  @override
  String get continueWithApple => 'Lanjutkan dengan Apple';

  @override
  String get continueWithGoogle => 'Lanjutkan dengan Google';

  @override
  String get byContinuingYouAgree => 'Dengan melanjutkan, Anda menyetujui ';

  @override
  String get termsOfService => 'Ketentuan Layanan';

  @override
  String get and => ' dan ';

  @override
  String get dataAndPrivacy => 'Data & Privasi';

  @override
  String get secureAuthViaAppleId => 'Autentikasi aman melalui Apple ID';

  @override
  String get secureAuthViaGoogleAccount => 'Autentikasi aman melalui Akun Google';

  @override
  String get whatWeCollect => 'Apa yang kami kumpulkan';

  @override
  String get dataCollectionMessage =>
      'Dengan melanjutkan, percakapan, rekaman, dan informasi pribadi Anda akan disimpan dengan aman di server kami untuk memberikan wawasan berbasis AI dan mengaktifkan semua fitur aplikasi.';

  @override
  String get dataProtection => 'Perlindungan Data';

  @override
  String get yourDataIsProtected => 'Data Anda dilindungi dan diatur oleh ';

  @override
  String get pleaseSelectYourPrimaryLanguage => 'Silakan pilih bahasa utama Anda';

  @override
  String get chooseYourLanguage => 'Pilih bahasa Anda';

  @override
  String get searchLanguages => 'Cari bahasa';

  @override
  String get selectALanguage => 'Pilih bahasa';

  @override
  String get tryDifferentSearchTerm => 'Coba istilah pencarian yang berbeda';

  @override
  String get pleaseEnterYourName => 'Silakan masukkan nama Anda';

  @override
  String get nameMustBeAtLeast2Characters => 'Nama harus minimal 2 karakter';

  @override
  String get tellUsHowYouWouldLikeToBeAddressed =>
      'Beri tahu kami bagaimana Anda ingin disapa. Ini membantu mempersonalisasi pengalaman Omi Anda.';

  @override
  String charactersCount(int count) {
    return '$count karakter';
  }

  @override
  String get microphoneAccess => 'Akses Mikrofon';

  @override
  String get recordAudioConversations => 'Rekam percakapan audio';

  @override
  String get screenRecording => 'Perekaman Layar';

  @override
  String get captureSystemAudioFromMeetings => 'Tangkap audio sistem dari rapat';

  @override
  String get screenRecordingDescription =>
      'Omi memerlukan izin perekaman layar untuk menangkap audio sistem dari rapat berbasis browser Anda.';

  @override
  String get accessibility => 'Aksesibilitas';

  @override
  String get detectBrowserBasedMeetings => 'Deteksi rapat berbasis browser';

  @override
  String get accessibilityDescription =>
      'Omi memerlukan izin aksesibilitas untuk mendeteksi saat Anda bergabung dengan rapat Zoom, Meet, atau Teams di browser Anda.';

  @override
  String get pleaseWait => 'Harap tunggu…';

  @override
  String get joinTheCommunity => 'Bergabunglah dengan komunitas!';

  @override
  String get loadingProfile => 'Memuat profil…';

  @override
  String get profileSettings => 'Pengaturan Profil';

  @override
  String get noEmailSet => 'Tidak ada email yang diatur';

  @override
  String get userIdCopiedToClipboard => 'ID pengguna disalin';

  @override
  String get yourInformation => 'Informasi Anda';

  @override
  String get setYourName => 'Atur Nama Anda';

  @override
  String get changeYourName => 'Ubah Nama Anda';

  @override
  String get voiceAndPeople => 'Suara & Orang';

  @override
  String get teachOmiYourVoice => 'Ajari Omi suara Anda';

  @override
  String get tellOmiWhoSaidIt => 'Beri tahu Omi siapa yang mengatakannya 🗣️';

  @override
  String get payment => 'Pembayaran';

  @override
  String get addOrChangeYourPaymentMethod => 'Tambah atau ubah metode pembayaran';

  @override
  String get preferences => 'Preferensi';

  @override
  String get helpImproveOmiBySharing => 'Bantu tingkatkan Omi dengan berbagi data analitik anonim';

  @override
  String get deleteAccount => 'Hapus Akun';

  @override
  String get deleteYourAccountAndAllData => 'Hapus akun dan semua data Anda';

  @override
  String get clearLogs => 'Hapus log';

  @override
  String get debugLogsCleared => 'Log debug dibersihkan';

  @override
  String get exportConversations => 'Ekspor Percakapan';

  @override
  String get exportAllConversationsToJson => 'Ekspor semua percakapan Anda ke file JSON.';

  @override
  String get conversationsExportStarted =>
      'Ekspor Percakapan Dimulai. Ini mungkin memakan waktu beberapa detik, harap tunggu.';

  @override
  String get mcpDescription =>
      'Untuk menghubungkan Omi dengan aplikasi lain untuk membaca, mencari, dan mengelola kenangan dan percakapan Anda. Buat kunci untuk memulai.';

  @override
  String get apiKeys => 'Kunci API';

  @override
  String errorLabel(String error) {
    return 'Kesalahan: $error';
  }

  @override
  String get noApiKeysFound => 'Tidak ada kunci API yang ditemukan. Buat satu untuk memulai.';

  @override
  String get advancedSettings => 'Pengaturan Lanjutan';

  @override
  String get triggersWhenNewConversationCreated => 'Dipicu ketika percakapan baru dibuat.';

  @override
  String get triggersWhenNewTranscriptReceived => 'Dipicu ketika transkrip baru diterima.';

  @override
  String get realtimeAudioBytes => 'Byte Audio Waktu Nyata';

  @override
  String get triggersWhenAudioBytesReceived => 'Dipicu ketika byte audio diterima.';

  @override
  String get everyXSeconds => 'Setiap x detik';

  @override
  String get triggersWhenDaySummaryGenerated => 'Dipicu ketika ringkasan hari dibuat.';

  @override
  String get tryLatestExperimentalFeatures => 'Coba fitur eksperimental terbaru dari Tim Omi.';

  @override
  String get transcriptionServiceDiagnosticStatus => 'Status diagnostik layanan transkripsi';

  @override
  String get enableDetailedDiagnosticMessages => 'Aktifkan pesan diagnostik terperinci dari layanan transkripsi';

  @override
  String get autoCreateAndTagNewSpeakers => 'Buat dan tandai pembicara baru secara otomatis';

  @override
  String get automaticallyCreateNewPerson => 'Secara otomatis buat orang baru ketika nama terdeteksi dalam transkrip.';

  @override
  String get pilotFeatures => 'Fitur Pilot';

  @override
  String get pilotFeaturesDescription => 'Fitur ini adalah tes dan tidak ada jaminan dukungan.';

  @override
  String get suggestFollowUpQuestion => 'Sarankan pertanyaan lanjutan';

  @override
  String get saveSettings => 'Simpan Pengaturan';

  @override
  String get syncingDeveloperSettings => 'Menyinkronkan Pengaturan Pengembang…';

  @override
  String get summary => 'Ringkasan';

  @override
  String get auto => 'Otomatis';

  @override
  String get noSummaryForApp =>
      'Tidak ada ringkasan yang tersedia untuk aplikasi ini. Coba aplikasi lain untuk hasil yang lebih baik.';

  @override
  String get tryAnotherApp => 'Coba Aplikasi Lain';

  @override
  String generatedBy(String appName) {
    return 'Dibuat oleh $appName';
  }

  @override
  String get overview => 'Ikhtisar';

  @override
  String get otherAppResults => 'Hasil Aplikasi Lain';

  @override
  String get unknownApp => 'Aplikasi tidak dikenal';

  @override
  String get noSummaryAvailable => 'Tidak Ada Ringkasan Tersedia';

  @override
  String get conversationNoSummaryYet => 'Percakapan ini belum memiliki ringkasan.';

  @override
  String get chooseSummarizationApp => 'Pilih Aplikasi Ringkasan';

  @override
  String setAsDefaultSummarizationApp(String appName) {
    return '$appName ditetapkan sebagai aplikasi ringkasan default';
  }

  @override
  String get letOmiChooseAutomatically => 'Biarkan Omi memilih aplikasi terbaik secara otomatis';

  @override
  String get deleteConversationConfirmation => 'Hapus percakapan ini? Tindakan ini tidak dapat dibatalkan.';

  @override
  String get conversationDeleted => 'Percakapan dihapus';

  @override
  String get generatingLink => 'Membuat tautan…';

  @override
  String get editConversation => 'Edit percakapan';

  @override
  String get conversationLinkCopiedToClipboard => 'Tautan percakapan disalin ke clipboard';

  @override
  String get conversationTranscriptCopiedToClipboard => 'Transkrip percakapan disalin ke clipboard';

  @override
  String get editConversationDialogTitle => 'Edit Percakapan';

  @override
  String get changeTheConversationTitle => 'Ubah judul percakapan';

  @override
  String get conversationTitle => 'Judul Percakapan';

  @override
  String get enterConversationTitle => 'Masukkan judul percakapan…';

  @override
  String get conversationTitleUpdatedSuccessfully => 'Judul percakapan berhasil diperbarui';

  @override
  String get failedToUpdateConversationTitle => 'Gagal memperbarui judul percakapan';

  @override
  String get errorUpdatingConversationTitle => 'Kesalahan memperbarui judul percakapan';

  @override
  String get settingUp => 'Mengatur…';

  @override
  String get startYourFirstRecording => 'Mulai rekaman pertama Anda';

  @override
  String get preparingSystemAudioCapture => 'Menyiapkan tangkapan audio sistem';

  @override
  String get reconnecting => 'Menyambung kembali…';

  @override
  String get recordingActive => 'Perekaman aktif';

  @override
  String get startRecording => 'Mulai merekam';

  @override
  String resumingInCountdown(String countdown) {
    return 'Melanjutkan dalam ${countdown}d…';
  }

  @override
  String get tapPlayToResume => 'Ketuk putar untuk melanjutkan';

  @override
  String get listeningForAudio => 'Mendengarkan audio…';

  @override
  String get preparingAudioCapture => 'Menyiapkan tangkapan audio';

  @override
  String get clickToBeginRecording => 'Klik untuk mulai merekam';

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
  String get initializing => 'Menginisialisasi…';

  @override
  String get recording => 'Merekam';

  @override
  String microphoneChangedResumingIn(String countdown) {
    return 'Mikrofon diubah. Melanjutkan dalam ${countdown}d';
  }

  @override
  String get clickPlayToResumeOrStop => 'Klik putar untuk melanjutkan atau berhenti untuk menyelesaikan';

  @override
  String get settingUpSystemAudioCapture => 'Mengatur tangkapan audio sistem';

  @override
  String get clickToBeginRecordingSystemAudio => 'Klik untuk mulai merekam audio sistem';

  @override
  String get you => 'Anda';

  @override
  String speakerWithId(String speakerId) {
    return 'Pembicara $speakerId';
  }

  @override
  String get translatedByOmi => 'diterjemahkan oleh Omi';

  @override
  String get backToConversations => 'Kembali ke Percakapan';

  @override
  String get systemAudio => 'Sistem';

  @override
  String get mic => 'Mikrofon';

  @override
  String audioInputSetTo(String deviceName) {
    return 'Input audio diatur ke $deviceName';
  }

  @override
  String errorSwitchingAudioDevice(String error) {
    return 'Kesalahan saat mengganti perangkat audio: $error';
  }

  @override
  String get selectAudioInput => 'Pilih Input Audio';

  @override
  String get loadingDevices => 'Memuat perangkat…';

  @override
  String get settingsHeader => 'PENGATURAN';

  @override
  String get plansAndBilling => 'Paket & Penagihan';

  @override
  String get calendarIntegration => 'Integrasi Kalender';

  @override
  String get dailySummary => 'Ringkasan Harian';

  @override
  String get developer => 'Pengembang';

  @override
  String get about => 'Tentang';

  @override
  String get selectTime => 'Pilih Waktu';

  @override
  String get accountGroup => 'Akun';

  @override
  String get signOutQuestion => 'Keluar?';

  @override
  String get signOutConfirmation =>
      'Anda perlu masuk lagi untuk melihat percakapan. Perangkat yang dipasangkan dan preferensi aplikasi tetap ada di ponsel ini.';

  @override
  String get customVocabularyHeader => 'KOSAKATA KUSTOM';

  @override
  String get addWordsDescription => 'Tambahkan kata-kata yang harus dikenali Omi selama transkripsi.';

  @override
  String get enterWordsHint => 'Masukkan kata (dipisahkan koma)';

  @override
  String get dailySummaryHeader => 'RINGKASAN HARIAN';

  @override
  String get dailySummaryTitle => 'Ringkasan Harian';

  @override
  String get dailySummaryDescription => 'Dapatkan ringkasan percakapan harian yang dipersonalisasi sebagai notifikasi.';

  @override
  String get deliveryTime => 'Waktu Pengiriman';

  @override
  String get subscription => 'Langganan';

  @override
  String get viewPlansAndUsage => 'Lihat Paket & Penggunaan';

  @override
  String get viewPlansDescription => 'Kelola langganan Anda dan lihat statistik penggunaan';

  @override
  String get addOrChangePaymentMethod => 'Tambahkan atau ubah metode pembayaran Anda';

  @override
  String get displayOptions => 'Opsi Tampilan';

  @override
  String get showMeetingsInMenuBar => 'Tampilkan Rapat di Bilah Menu';

  @override
  String get displayUpcomingMeetingsDescription => 'Tampilkan rapat mendatang di bilah menu';

  @override
  String get showEventsWithoutParticipants => 'Tampilkan Acara Tanpa Peserta';

  @override
  String get includePersonalEventsDescription => 'Sertakan acara pribadi tanpa peserta';

  @override
  String get upcomingMeetings => 'Pertemuan Mendatang';

  @override
  String get checkingNext7Days => 'Memeriksa 7 hari ke depan';

  @override
  String get shortcuts => 'Pintasan';

  @override
  String get shortcutChangeInstruction => 'Klik pintasan untuk mengubahnya. Tekan Escape untuk membatalkan.';

  @override
  String get importDataDescription => 'Impor data dari sumber lain';

  @override
  String get exportConversationsDescription => 'Ekspor percakapan ke JSON';

  @override
  String get exportingConversations => 'Mengekspor percakapan…';

  @override
  String get deleteKnowledgeGraphQuestion => 'Hapus Grafik Pengetahuan?';

  @override
  String get connectOmiWithAI => 'Hubungkan Omi dengan asisten AI';

  @override
  String get noAPIKeys => 'Tidak ada kunci API. Buat satu untuk memulai.';

  @override
  String get autoCreateWhenDetected => 'Buat otomatis saat nama terdeteksi';

  @override
  String get trackPersonalGoals => 'Lacak tujuan pribadi di halaman utama';

  @override
  String get endpointURL => 'URL Endpoint';

  @override
  String get links => 'Tautan';

  @override
  String get discordMemberCount => '8000+ anggota di Discord';

  @override
  String get userInformation => 'Informasi Pengguna';

  @override
  String get capabilities => 'Kemampuan';

  @override
  String get previewScreenshots => 'Pratinjau tangkapan layar';

  @override
  String get holdOnPreparingForm => 'Tunggu sebentar, kami sedang menyiapkan formulir untuk Anda';

  @override
  String get bySubmittingYouAgreeToOmi => 'Dengan mengirimkan, Anda menyetujui ';

  @override
  String get termsAndPrivacyPolicy => 'Syarat & Kebijakan Privasi';

  @override
  String get helpsDiagnoseIssuesAutoDeletes => 'Membantu mendiagnosis masalah. Otomatis dihapus setelah 3 hari.';

  @override
  String get manageYourApp => 'Kelola Aplikasi Anda';

  @override
  String get updatingYourApp => 'Memperbarui aplikasi Anda';

  @override
  String get fetchingYourAppDetails => 'Mengambil detail aplikasi Anda';

  @override
  String get updateAppQuestion => 'Perbarui Aplikasi?';

  @override
  String get updateAppConfirmation => 'Perubahan akan tayang setelah ditinjau oleh tim kami.';

  @override
  String get updateApp => 'Perbarui Aplikasi';

  @override
  String get createAndSubmitNewApp => 'Buat dan kirim aplikasi baru';

  @override
  String appsCount(String count) {
    return 'Aplikasi ($count)';
  }

  @override
  String privateAppsCount(String count) {
    return 'Aplikasi Pribadi ($count)';
  }

  @override
  String publicAppsCount(String count) {
    return 'Aplikasi Publik ($count)';
  }

  @override
  String get no => 'Tidak';

  @override
  String get subscriptionCancelledSuccessfully =>
      'Langganan berhasil dibatalkan. Akan tetap aktif hingga akhir periode penagihan saat ini.';

  @override
  String get failedToCancelSubscription => 'Gagal membatalkan langganan. Silakan coba lagi.';

  @override
  String get invalidPaymentUrl => 'URL pembayaran tidak valid';

  @override
  String get permissionsAndTriggers => 'Izin & Pemicu';

  @override
  String get chatFeatures => 'Fitur Obrolan';

  @override
  String get uninstall => 'Copot pemasangan';

  @override
  String get installs => 'PEMASANGAN';

  @override
  String get priceLabel => 'HARGA';

  @override
  String get updatedLabel => 'DIPERBARUI';

  @override
  String get createdLabel => 'DIBUAT';

  @override
  String get featuredLabel => 'UNGGULAN';

  @override
  String get cancelSubscriptionQuestion => 'Batalkan Langganan?';

  @override
  String get cancelSubscriptionConfirmation =>
      'Anda akan tetap memiliki akses hingga akhir periode penagihan saat ini.';

  @override
  String get cancelSubscriptionButton => 'Batalkan Langganan';

  @override
  String get cancelling => 'Membatalkan…';

  @override
  String get betaTesterMessage =>
      'Anda adalah penguji beta untuk aplikasi ini. Belum dipublikasikan. Akan dipublikasikan setelah disetujui.';

  @override
  String get appUnderReviewMessage =>
      'Aplikasi Anda sedang ditinjau dan hanya terlihat oleh Anda. Akan dipublikasikan setelah disetujui.';

  @override
  String get appRejectedMessage => 'Aplikasi Anda ditolak. Perbarui detail dan kirim ulang untuk ditinjau.';

  @override
  String get invalidIntegrationUrl => 'URL integrasi tidak valid';

  @override
  String get tapToComplete => 'Ketuk untuk menyelesaikan';

  @override
  String get invalidSetupInstructionsUrl => 'URL instruksi pengaturan tidak valid';

  @override
  String get pushToTalk => 'Tekan untuk Bicara';

  @override
  String get summaryPrompt => 'Prompt Ringkasan';

  @override
  String get pleaseSelectARating => 'Silakan pilih penilaian';

  @override
  String get reviewAddedSuccessfully => 'Ulasan berhasil ditambahkan 🚀';

  @override
  String get reviewUpdatedSuccessfully => 'Ulasan berhasil diperbarui 🚀';

  @override
  String get failedToSubmitReview => 'Gagal mengirim ulasan. Silakan coba lagi.';

  @override
  String get addYourReview => 'Tambahkan Ulasan Anda';

  @override
  String get editYourReview => 'Edit Ulasan Anda';

  @override
  String get writeAReviewOptional => 'Tulis ulasan (opsional)';

  @override
  String get submitReview => 'Kirim Ulasan';

  @override
  String get updateReview => 'Perbarui Ulasan';

  @override
  String get yourReview => 'Ulasan Anda';

  @override
  String get anonymousUser => 'Pengguna Anonim';

  @override
  String get issueActivatingApp => 'Terjadi masalah saat mengaktifkan aplikasi ini. Silakan coba lagi.';

  @override
  String get dataAccessNoticeDescription => 'Data Anda diproses secara aman sesuai pengaturan privasi Anda';

  @override
  String get copyUrl => 'Salin URL';

  @override
  String get txtFormat => 'TXT';

  @override
  String get pdfFormat => 'PDF';

  @override
  String get weekdayMon => 'Sen';

  @override
  String get weekdayTue => 'Sel';

  @override
  String get weekdayWed => 'Rab';

  @override
  String get weekdayThu => 'Kam';

  @override
  String get weekdayFri => 'Jum';

  @override
  String get weekdaySat => 'Sab';

  @override
  String get weekdaySun => 'Min';

  @override
  String serviceIntegrationComingSoon(String serviceName) {
    return 'Integrasi $serviceName segera hadir';
  }

  @override
  String alreadyExportedTo(String platform) {
    return 'Sudah diekspor ke $platform';
  }

  @override
  String get anotherPlatform => 'platform lain';

  @override
  String pleaseAuthenticateWithService(String serviceName) {
    return 'Silakan autentikasi dengan $serviceName di Pengaturan > Integrasi Tugas';
  }

  @override
  String addingToService(String serviceName) {
    return 'Menambahkan ke $serviceName…';
  }

  @override
  String addedToService(String serviceName) {
    return 'Ditambahkan ke $serviceName';
  }

  @override
  String failedToAddToService(String serviceName) {
    return 'Gagal menambahkan ke $serviceName';
  }

  @override
  String get permissionDeniedForAppleReminders => 'Izin ditolak untuk Apple Reminders';

  @override
  String failedToCreateApiKey(String error) {
    return 'Gagal membuat kunci API penyedia: $error';
  }

  @override
  String get createAKey => 'Buat Kunci';

  @override
  String get apiKeyRevokedSuccessfully => 'Kunci API berhasil dicabut';

  @override
  String failedToRevokeApiKey(String error) {
    return 'Gagal mencabut kunci API: $error';
  }

  @override
  String get omiApiKeys => 'Kunci API Omi';

  @override
  String get apiKeysDescription =>
      'Kunci API digunakan untuk autentikasi saat aplikasi Anda berkomunikasi dengan server Omi. Kunci ini memungkinkan aplikasi Anda membuat memori dan mengakses layanan Omi lainnya dengan aman.';

  @override
  String get aboutOmiApiKeys => 'Tentang Kunci API Omi';

  @override
  String get yourNewKey => 'Kunci baru Anda:';

  @override
  String get copyToClipboard => 'Salin ke papan klip';

  @override
  String get pleaseCopyKeyNow => 'Silakan salin sekarang dan simpan di tempat yang aman. ';

  @override
  String get willNotSeeAgain => 'Anda tidak akan dapat melihatnya lagi.';

  @override
  String get revokeKey => 'Cabut kunci';

  @override
  String get revokeApiKeyQuestion => 'Cabut Kunci API?';

  @override
  String get revokeApiKeyWarning =>
      'Aplikasi yang menggunakan kunci ini kehilangan akses API. Tindakan ini tidak dapat dibatalkan.';

  @override
  String get revoke => 'Cabut';

  @override
  String get whatWouldYouLikeToCreate => 'Apa yang ingin Anda buat?';

  @override
  String get createAnApp => 'Buat Aplikasi';

  @override
  String get itemApp => 'Aplikasi';

  @override
  String keepItemPublic(String item) {
    return 'Pertahankan $item Publik';
  }

  @override
  String makeItemPublicQuestion(String item) {
    return 'Jadikan $item Publik?';
  }

  @override
  String makeItemPrivateQuestion(String item) {
    return 'Jadikan $item Pribadi?';
  }

  @override
  String makeItemPublicExplanation(String item) {
    return 'Jika Anda menjadikan $item publik, dapat digunakan oleh semua orang';
  }

  @override
  String makeItemPrivateExplanation(String item) {
    return 'Jika Anda menjadikan $item pribadi sekarang, itu akan berhenti bekerja untuk semua orang dan hanya akan terlihat oleh Anda';
  }

  @override
  String get manageApp => 'Kelola Aplikasi';

  @override
  String deleteItemTitle(String item) {
    return 'Hapus $item';
  }

  @override
  String deleteItemQuestion(String item) {
    return 'Hapus $item?';
  }

  @override
  String deleteItemConfirmation(String item) {
    return '$item akan dihapus. Tindakan ini tidak dapat dibatalkan.';
  }

  @override
  String get revokeKeyQuestion => 'Cabut Kunci?';

  @override
  String revokeKeyConfirmation(String keyName) {
    return 'Semua yang menggunakan \"$keyName\" akan kehilangan akses. Tindakan ini tidak dapat dibatalkan.';
  }

  @override
  String get createNewKey => 'Buat Kunci Baru';

  @override
  String get keyNameHint => 'mis., Claude Desktop';

  @override
  String get pleaseEnterAName => 'Silakan masukkan nama.';

  @override
  String failedToCreateKeyWithError(String error) {
    return 'Gagal membuat kunci: $error';
  }

  @override
  String get failedToCreateKeyTryAgain => 'Gagal membuat kunci. Silakan coba lagi.';

  @override
  String get keyCreated => 'Kunci Dibuat';

  @override
  String get keyCreatedMessage =>
      'Kunci baru Anda telah dibuat. Silakan salin sekarang. Anda tidak akan dapat melihatnya lagi.';

  @override
  String get keyWord => 'Kunci';

  @override
  String get externalAppAccess => 'Akses Aplikasi Eksternal';

  @override
  String get externalAppAccessDescription =>
      'Aplikasi terinstal berikut memiliki integrasi eksternal dan dapat mengakses data Anda, seperti percakapan dan kenangan.';

  @override
  String get noExternalAppsHaveAccess => 'Tidak ada aplikasi eksternal yang memiliki akses ke data Anda.';

  @override
  String get maximumSecurityE2ee => 'Keamanan Maksimum (E2EE)';

  @override
  String get importantTradeoffs => 'Pertimbangan Penting:';

  @override
  String get e2eeTradeoff1 => '• Beberapa fitur seperti integrasi aplikasi eksternal mungkin dinonaktifkan.';

  @override
  String get e2eeTradeoff2 => '• Jika Anda kehilangan kata sandi, data Anda tidak dapat dipulihkan.';

  @override
  String get featureComingSoon => 'Fitur ini akan segera hadir!';

  @override
  String get migrationInProgressMessage =>
      'Migrasi sedang berlangsung. Anda tidak dapat mengubah tingkat perlindungan sampai selesai.';

  @override
  String get migrationFailed => 'Migrasi Gagal';

  @override
  String migratingFromTo(String source, String target) {
    return 'Memigrasikan dari $source ke $target';
  }

  @override
  String objectsCount(String processed, String total) {
    return '$processed / $total objek';
  }

  @override
  String get secureEncryption => 'Enkripsi Aman';

  @override
  String get endToEndEncryption => 'Enkripsi End-to-End';

  @override
  String get dataAlwaysEncrypted =>
      'Terlepas dari levelnya, data Anda selalu dienkripsi saat diam dan dalam perjalanan.';

  @override
  String get readOnlyScope => 'Hanya Baca';

  @override
  String get fullAccessScope => 'Akses Penuh';

  @override
  String get readScope => 'Baca';

  @override
  String get writeScope => 'Tulis';

  @override
  String get apiKeyCreated => 'Kunci API Dibuat!';

  @override
  String get saveKeyWarning => 'Simpan kunci ini sekarang! Anda tidak akan bisa melihatnya lagi.';

  @override
  String get yourApiKey => 'KUNCI API ANDA';

  @override
  String get tapToCopy => 'Ketuk untuk menyalin';

  @override
  String get copyKey => 'Salin Kunci';

  @override
  String get createApiKey => 'Buat Kunci API';

  @override
  String get accessDataProgrammatically => 'Akses data Anda secara terprogram';

  @override
  String get keyNameLabel => 'NAMA KUNCI';

  @override
  String get keyNamePlaceholder => 'mis., Integrasi Aplikasi Saya';

  @override
  String get permissionsLabel => 'IZIN';

  @override
  String get permissionsInfoNote => 'R = Baca, W = Tulis. Default hanya baca jika tidak ada yang dipilih.';

  @override
  String get developerApi => 'API Pengembang';

  @override
  String get createAKeyToGetStarted => 'Buat kunci untuk memulai';

  @override
  String errorWithMessage(String error) {
    return 'Kesalahan: $error';
  }

  @override
  String get omiTraining => 'Pelatihan Omi';

  @override
  String get trainingDataProgram => 'Program Data Pelatihan';

  @override
  String get getOmiUnlimitedFree => 'Dapatkan Omi Pro gratis dengan menyumbangkan data Anda untuk melatih model AI.';

  @override
  String get trainingDataBullets => '• Datamu membantu meningkatkan model AI\n• Hanya data non-sensitif yang dibagikan';

  @override
  String get learnMoreAtOmiTraining => 'Pelajari lebih lanjut di omi.me/training';

  @override
  String get agreeToContributeData => 'Saya memahami dan setuju untuk menyumbangkan data saya untuk pelatihan AI';

  @override
  String get submitRequest => 'Kirim Permintaan';

  @override
  String get thankYouRequestUnderReview =>
      'Terima kasih! Permintaan Anda sedang ditinjau. Kami akan memberi tahu Anda setelah disetujui.';

  @override
  String planRemainsActiveUntil(String date) {
    return 'Paket Anda akan tetap aktif hingga $date. Setelah itu, Anda akan kehilangan akses ke fitur tak terbatas.';
  }

  @override
  String get confirmCancellation => 'Konfirmasi Pembatalan';

  @override
  String get keepMyPlan => 'Pertahankan Paket Saya';

  @override
  String get subscriptionSetToCancel => 'Langganan Anda diatur untuk dibatalkan di akhir periode.';

  @override
  String get switchedToOnDevice => 'Beralih ke transkripsi di perangkat';

  @override
  String get couldNotSwitchToFreePlan => 'Tidak dapat beralih ke paket gratis. Silakan coba lagi.';

  @override
  String get couldNotLoadPlans => 'Tidak dapat memuat paket yang tersedia. Silakan coba lagi.';

  @override
  String get selectedPlanNotAvailable => 'Paket yang dipilih tidak tersedia. Silakan coba lagi.';

  @override
  String get upgradeToAnnualPlan => 'Tingkatkan ke Paket Tahunan';

  @override
  String get importantBillingInfo => 'Informasi Penagihan Penting:';

  @override
  String get monthlyPlanContinues => 'Paket bulanan Anda saat ini akan berlanjut hingga akhir periode penagihan';

  @override
  String get paymentMethodCharged =>
      'Metode pembayaran Anda yang ada akan dikenakan biaya secara otomatis saat paket bulanan Anda berakhir';

  @override
  String get annualSubscriptionStarts =>
      'Langganan tahunan 12 bulan Anda akan dimulai secara otomatis setelah pembayaran';

  @override
  String get thirteenMonthsCoverage => 'Anda akan mendapatkan total 13 bulan cakupan (bulan ini + 12 bulan tahunan)';

  @override
  String get confirmUpgrade => 'Konfirmasi Peningkatan';

  @override
  String get confirmPlanChange => 'Konfirmasi Perubahan Paket';

  @override
  String get confirmAndProceed => 'Konfirmasi & Lanjutkan';

  @override
  String get upgradeScheduled => 'Peningkatan Dijadwalkan';

  @override
  String get changePlan => 'Ubah Paket';

  @override
  String get upgradeAlreadyScheduled => 'Peningkatan Anda ke paket tahunan sudah dijadwalkan';

  @override
  String get youAreOnUnlimitedPlan => 'Anda berada di Paket Tak Terbatas.';

  @override
  String planEndedOn(String date) {
    return 'Paket Anda berakhir pada $date.\nBerlangganan lagi sekarang - Anda akan dikenakan biaya segera untuk periode penagihan baru.';
  }

  @override
  String yourPlanEndsOn(String plan, String date) {
    return 'Paket $plan Anda berakhir pada $date.';
  }

  @override
  String resubscribeNowNoChargeUntil(String date) {
    return 'Berlangganan lagi sekarang untuk mempertahankan manfaat Anda - tidak ada biaya hingga $date.';
  }

  @override
  String planSetToCancelOn(String date) {
    return 'Paket Anda diatur untuk dibatalkan pada $date.\nBerlangganan lagi sekarang untuk mempertahankan manfaat Anda - tidak ada biaya hingga $date.';
  }

  @override
  String get annualPlanStartsAutomatically =>
      'Paket tahunan Anda akan dimulai secara otomatis saat paket bulanan Anda berakhir.';

  @override
  String yourPlanWillRenewOn(String plan, String date) {
    return 'Paket $plan Anda akan diperpanjang pada $date.';
  }

  @override
  String planRenewsOn(String date) {
    return 'Paket Anda diperbarui pada $date.';
  }

  @override
  String get unlimitedConversations => 'Percakapan tak terbatas';

  @override
  String get askOmiAnything => 'Tanya Omi apa saja tentang hidup Anda';

  @override
  String get unlockOmiInfiniteMemory => 'Kenangan tanpa batas';

  @override
  String get youreOnAnnualPlan => 'Anda berada di Paket Tahunan';

  @override
  String get alreadyBestValuePlan => 'Anda sudah memiliki paket dengan nilai terbaik. Tidak perlu perubahan.';

  @override
  String get unableToLoadPlans => 'Gagal memuat paket';

  @override
  String get checkConnectionTryAgain => 'Periksa koneksi Anda lalu coba lagi.';

  @override
  String get useFreePlan => 'Gunakan Paket Gratis';

  @override
  String get continueText => 'Lanjutkan';

  @override
  String get checkoutExistingSubscription =>
      'Anda sudah memiliki langganan. Kelola langganan saat ini alih-alih memulai yang baru.';

  @override
  String get resubscribeFirstToChangePlans => 'Berlangganan lagi dulu untuk mengubah paket.';

  @override
  String get resubscribe => 'Berlangganan lagi';

  @override
  String get couldNotOpenPaymentSettings => 'Tidak dapat membuka pengaturan pembayaran. Silakan coba lagi.';

  @override
  String get managePaymentMethod => 'Kelola Metode Pembayaran';

  @override
  String get cancelSubscription => 'Batalkan Langganan';

  @override
  String endsOnDate(String date) {
    return 'Berakhir pada $date';
  }

  @override
  String get active => 'Aktif';

  @override
  String get freePlan => 'Paket Gratis';

  @override
  String get configure => 'Konfigurasi';

  @override
  String get privacyInformation => 'Informasi Privasi';

  @override
  String get yourPrivacyMattersToUs => 'Privasi Anda Penting bagi Kami';

  @override
  String get whatWeTrack => 'Apa yang Kami Lacak';

  @override
  String get anonymityAndPrivacy => 'Anonimitas dan Privasi';

  @override
  String get optInAndOptOutOptions => 'Opsi Ikut Serta dan Tidak Ikut Serta';

  @override
  String get ourCommitment => 'Komitmen Kami';

  @override
  String get password => 'Kata Sandi';

  @override
  String get saveCredentials => 'Simpan Kredensial';

  @override
  String get clearCredentials => 'Hapus Kredensial';

  @override
  String summaryGeneratedForDate(String date) {
    return 'Ringkasan dibuat untuk $date';
  }

  @override
  String get failedToGenerateSummaryCheckConversations =>
      'Gagal membuat ringkasan. Pastikan Anda memiliki percakapan untuk hari itu.';

  @override
  String get summaryNotFound => 'Ringkasan tidak ditemukan';

  @override
  String get yourDaysJourney => 'Perjalanan Hari Anda';

  @override
  String get highlights => 'Sorotan';

  @override
  String get unresolvedQuestions => 'Pertanyaan Belum Terjawab';

  @override
  String get decisions => 'Keputusan';

  @override
  String get learnings => 'Pembelajaran';

  @override
  String get autoDeletesAfterThreeDays => 'Hapus otomatis setelah 3 hari.';

  @override
  String get knowledgeGraphDeletedSuccessfully => 'Grafik Pengetahuan berhasil dihapus';

  @override
  String get exportStartedMayTakeFewSeconds => 'Ekspor dimulai. Ini mungkin memerlukan beberapa detik…';

  @override
  String get configureDailySummaryDigest => 'Konfigurasikan ringkasan tugas harian Anda';

  @override
  String accessesDataTypes(String dataTypes) {
    return 'Mengakses $dataTypes';
  }

  @override
  String triggeredByType(String triggerType) {
    return 'dipicu oleh $triggerType';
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
  String get noSpecificDataAccessConfigured => 'Tidak ada akses data spesifik yang dikonfigurasi.';

  @override
  String get minutes => 'menit';

  @override
  String get omiHas => 'Omi memiliki:';

  @override
  String get premiumMinutesUsed => 'Menit premium digunakan.';

  @override
  String get setupOnDevice => 'Atur di perangkat';

  @override
  String get forUnlimitedFreeTranscription => 'untuk transkripsi gratis tanpa batas.';

  @override
  String premiumMinsLeft(int count) {
    return '$count menit premium tersisa.';
  }

  @override
  String get alwaysAvailable => 'selalu tersedia.';

  @override
  String get importHistory => 'Riwayat Impor';

  @override
  String get noImportsYet => 'Belum ada impor';

  @override
  String get selectZipFileToImport => 'Pilih file .zip untuk diimpor!';

  @override
  String get otherDevicesComingSoon => 'Perangkat lain segera hadir';

  @override
  String get deleteAllLimitlessConversations => 'Hapus Semua Percakapan Limitless?';

  @override
  String get deleteAllLimitlessWarning =>
      'Semua percakapan yang diimpor dari Limitless akan dihapus. Tindakan ini tidak dapat dibatalkan.';

  @override
  String deletedLimitlessConversations(int count) {
    return 'Menghapus $count percakapan Limitless';
  }

  @override
  String get failedToDeleteConversations => 'Gagal menghapus percakapan';

  @override
  String get deleteImportedData => 'Hapus Data yang Diimpor';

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
    return '$count percakapan';
  }

  @override
  String get pleaseEnterName => 'Silakan masukkan nama';

  @override
  String get nameMustBeBetweenCharacters => 'Nama harus antara 2 dan 40 karakter';

  @override
  String get deleteSampleQuestion => 'Hapus Sampel?';

  @override
  String deleteSampleConfirmation(String name) {
    return 'Sampel suara $name akan dihapus. Tindakan ini tidak dapat dibatalkan.';
  }

  @override
  String get confirmDeletion => 'Konfirmasi Penghapusan';

  @override
  String deletePersonConfirmation(String name) {
    return 'Tindakan ini menghapus sampel suara $name dan tidak dapat dibatalkan. Ucapannya di percakapan sebelumnya menjadi pembicara tanpa nama.';
  }

  @override
  String get howItWorksTitle => 'Bagaimana cara kerjanya?';

  @override
  String get tapToDelete => 'Ketuk untuk menghapus';

  @override
  String get newTag => 'BARU';

  @override
  String get needHelpChatWithUs => 'Butuh bantuan? Hubungi kami';

  @override
  String get localStorageEnabled => 'Penyimpanan lokal diaktifkan';

  @override
  String get localStorageDisabled => 'Penyimpanan lokal dinonaktifkan';

  @override
  String failedToUpdateSettings(String error) {
    return 'Gagal memperbarui pengaturan: $error';
  }

  @override
  String get privacyNotice => 'Pemberitahuan Privasi';

  @override
  String get recordingsMayCaptureOthers =>
      'Rekaman dapat menangkap suara orang lain. Pastikan Anda memiliki persetujuan dari semua peserta sebelum mengaktifkan.';

  @override
  String get enable => 'Aktifkan';

  @override
  String get storeAudioOnPhone => 'Simpan audio di ponsel';

  @override
  String get on => 'Aktif';

  @override
  String get storeAudioDescription =>
      'Percakapan terbaru langsung diputar dari ponsel Anda. Omi menyimpan rekaman 7 hari terakhir, hingga 2 GB, dan selalu menyimpan audio yang belum diunggah. Pilih Selalu untuk menyimpan semuanya.';

  @override
  String get cloudStorageEnabled => 'Penyimpanan cloud diaktifkan';

  @override
  String get cloudStorageDisabled => 'Penyimpanan cloud dinonaktifkan';

  @override
  String get enableCloudStorage => 'Aktifkan Penyimpanan Cloud';

  @override
  String get storeAudioOnCloud => 'Simpan Audio di Cloud';

  @override
  String get cloudStorageDialogMessage =>
      'Rekaman real-time Anda akan disimpan di penyimpanan cloud pribadi saat Anda berbicara.';

  @override
  String get storeAudioCloudDescription => 'Mengunggah rekamanmu saat kamu berbicara agar bisa diputar ulang nanti.';

  @override
  String get downloadingFirmware => 'Mengunduh Firmware';

  @override
  String get installingFirmware => 'Memasang Firmware';

  @override
  String get firmwareUpdateWarning => 'Jangan tutup aplikasi atau matikan perangkat. Ini dapat merusak perangkat Anda.';

  @override
  String get firmwareUpdated => 'Firmware Diperbarui';

  @override
  String restartDeviceToComplete(Object deviceName) {
    return 'Silakan mulai ulang $deviceName Anda untuk menyelesaikan pembaruan.';
  }

  @override
  String get yourDeviceIsUpToDate => 'Perangkat Anda sudah diperbarui';

  @override
  String get currentVersion => 'Versi Saat Ini';

  @override
  String get latestVersion => 'Versi Terbaru';

  @override
  String get whatsNew => 'Yang Baru';

  @override
  String get installUpdate => 'Pasang Pembaruan';

  @override
  String get updateNow => 'Perbarui Sekarang';

  @override
  String get updateGuide => 'Panduan Pembaruan';

  @override
  String get checkingForUpdates => 'Memeriksa Pembaruan';

  @override
  String get checkingFirmwareVersion => 'Memeriksa versi firmware…';

  @override
  String get firmwareUpdate => 'Pembaruan Firmware';

  @override
  String get payments => 'Pembayaran';

  @override
  String get connectPaymentMethodInfo =>
      'Hubungkan metode pembayaran di bawah untuk mulai menerima pembayaran untuk aplikasi Anda.';

  @override
  String get selectedPaymentMethod => 'Metode Pembayaran Terpilih';

  @override
  String get availablePaymentMethods => 'Metode Pembayaran Tersedia';

  @override
  String get activeStatus => 'Aktif';

  @override
  String get connectedStatus => 'Terhubung';

  @override
  String get notConnectedStatus => 'Tidak Terhubung';

  @override
  String get setActive => 'Tetapkan Aktif';

  @override
  String get getPaidThroughStripe => 'Dapatkan bayaran untuk penjualan aplikasi Anda melalui Stripe';

  @override
  String get monthlyPayouts => 'Pembayaran bulanan';

  @override
  String get monthlyPayoutsDescription =>
      'Terima pembayaran bulanan langsung ke akun Anda saat mencapai \$10 dalam penghasilan';

  @override
  String get secureAndReliable => 'Aman dan andal';

  @override
  String get stripeSecureDescription => 'Stripe memastikan transfer pendapatan aplikasi Anda yang aman dan tepat waktu';

  @override
  String get selectYourCountry => 'Pilih negara Anda';

  @override
  String get countrySelectionPermanent => 'Pilihan negara Anda bersifat permanen dan tidak dapat diubah nanti.';

  @override
  String get byClickingConnectNow => 'Dengan mengklik \"Hubungkan Sekarang\" Anda menyetujui';

  @override
  String get stripeConnectedAccountAgreement => 'Perjanjian Akun Terhubung Stripe';

  @override
  String get errorConnectingToStripe => 'Kesalahan menghubungkan ke Stripe! Silakan coba lagi nanti.';

  @override
  String get connectingYourStripeAccount => 'Menghubungkan akun Stripe Anda';

  @override
  String get stripeOnboardingInstructions =>
      'Silakan selesaikan proses orientasi Stripe di browser Anda. Halaman ini akan diperbarui secara otomatis setelah selesai.';

  @override
  String get failedTryAgain => 'Gagal? Coba Lagi';

  @override
  String get illDoItLater => 'Saya akan melakukannya nanti';

  @override
  String get successfullyConnected => 'Berhasil Terhubung!';

  @override
  String get stripeReadyForPayments =>
      'Akun Stripe Anda sekarang siap menerima pembayaran. Anda dapat mulai menghasilkan dari penjualan aplikasi segera.';

  @override
  String get updateStripeDetails => 'Perbarui Detail Stripe';

  @override
  String get errorUpdatingStripeDetails => 'Kesalahan memperbarui detail Stripe! Silakan coba lagi nanti.';

  @override
  String get updatePayPal => 'Perbarui PayPal';

  @override
  String get setUpPayPal => 'Siapkan PayPal';

  @override
  String get updatePayPalAccountDetails => 'Perbarui detail akun PayPal Anda';

  @override
  String get connectPayPalToReceivePayments =>
      'Hubungkan akun PayPal Anda untuk mulai menerima pembayaran untuk aplikasi Anda';

  @override
  String get paypalEmail => 'Email PayPal';

  @override
  String get paypalMeLink => 'Tautan PayPal.me';

  @override
  String get stripeRecommendation =>
      'Jika Stripe tersedia di negara Anda, kami sangat menyarankan untuk menggunakannya untuk pembayaran yang lebih cepat dan mudah.';

  @override
  String get updatePayPalDetails => 'Perbarui Detail PayPal';

  @override
  String get savePayPalDetails => 'Simpan Detail PayPal';

  @override
  String get pleaseEnterPayPalEmail => 'Silakan masukkan email PayPal Anda';

  @override
  String get pleaseEnterPayPalMeLink => 'Silakan masukkan tautan PayPal.me Anda';

  @override
  String get doNotIncludeHttpInLink => 'Jangan sertakan http atau https atau www dalam tautan';

  @override
  String get pleaseEnterValidPayPalMeLink => 'Silakan masukkan tautan PayPal.me yang valid';

  @override
  String get pleaseEnterValidEmail => 'Silakan masukkan alamat email yang valid';

  @override
  String get syncingYourRecordings => 'Menyinkronkan rekaman Anda';

  @override
  String get syncYourRecordings => 'Sinkronkan rekaman Anda';

  @override
  String get syncNow => 'Sinkronkan sekarang';

  @override
  String get error => 'Kesalahan';

  @override
  String get speechSamples => 'Sampel suara';

  @override
  String additionalSampleIndex(String index) {
    return 'Sampel tambahan $index';
  }

  @override
  String durationSeconds(String seconds) {
    return 'Durasi: $seconds detik';
  }

  @override
  String get additionalSpeechSampleRemoved => 'Sampel suara tambahan dihapus';

  @override
  String get consentDataMessage =>
      'Dengan melanjutkan, percakapan, rekaman, dan informasi pribadi Anda akan disimpan dengan aman di server kami. Rekaman audio dan transkrip Anda diproses oleh layanan AI pihak ketiga (termasuk Deepgram untuk transkripsi dan OpenAI untuk analisis) untuk memberikan Anda wawasan berbasis AI dan mengaktifkan semua fitur aplikasi.';

  @override
  String get tasksEmptyStateMessage => 'Mulai percakapan untuk membuat tugas.';

  @override
  String get clearChatAction => 'Hapus obrolan';

  @override
  String get enableApps => 'Aktifkan aplikasi';

  @override
  String get omiAppName => 'Omi';

  @override
  String get showMore => 'tampilkan lebih ↓';

  @override
  String get showLess => 'tampilkan lebih sedikit ↑';

  @override
  String get loadingYourRecording => 'Memuat rekaman Anda…';

  @override
  String get photoDiscardedMessage => 'Foto ini dibuang karena tidak signifikan.';

  @override
  String get analyzing => 'Menganalisis…';

  @override
  String get searchCountries => 'Cari negara...';

  @override
  String get checkingAppleWatch => 'Memeriksa Apple Watch…';

  @override
  String get installOmiOnAppleWatch => 'Instal Omi di\nApple Watch Anda';

  @override
  String get installOmiOnAppleWatchDescription =>
      'Untuk menggunakan Apple Watch dengan Omi, Anda perlu menginstal aplikasi Omi di jam tangan Anda terlebih dahulu.';

  @override
  String get openOmiOnAppleWatch => 'Buka Omi di\nApple Watch Anda';

  @override
  String get openOmiOnAppleWatchDescription =>
      'Aplikasi Omi sudah terinstal di Apple Watch Anda. Buka dan ketuk Mulai untuk memulai.';

  @override
  String get openWatchApp => 'Buka Aplikasi Watch';

  @override
  String get iveInstalledAndOpenedTheApp => 'Saya Sudah Menginstal & Membuka Aplikasi';

  @override
  String get unableToOpenWatchApp =>
      'Buka aplikasi Watch di iPhone Anda. Temukan Omi di bagian Aplikasi yang Tersedia dan ketuk Instal.';

  @override
  String get appleWatchConnectedSuccessfully => 'Apple Watch berhasil terhubung!';

  @override
  String get appleWatchNotReachable =>
      'Kami tidak dapat terhubung ke Apple Watch Anda. Buka Omi di jam Anda dan coba lagi.';

  @override
  String errorCheckingConnection(String error) {
    return 'Kesalahan memeriksa koneksi: $error';
  }

  @override
  String get muted => 'Dibisukan';

  @override
  String get processNow => 'Proses sekarang';

  @override
  String get finishedConversation => 'Percakapan selesai?';

  @override
  String get stopRecordingConfirmation => 'Hentikan perekaman dan ringkas percakapan sekarang?';

  @override
  String get conversationEndsManually => 'Percakapan hanya akan berakhir secara manual.';

  @override
  String conversationSummarizedAfterMinutes(int minutes, String suffix) {
    return 'Percakapan dirangkum setelah $minutes menit$suffix tanpa bicara.';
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
  String get testConversationPrompt => 'Uji prompt percakapan';

  @override
  String get prompt => 'Prompt';

  @override
  String get result => 'Hasil:';

  @override
  String get compareTranscripts => 'Bandingkan transkrip';

  @override
  String get notHelpful => 'Tidak membantu';

  @override
  String get exportTasksWithOneTap => 'Ekspor tugas dengan satu ketukan!';

  @override
  String get inProgress => 'Sedang diproses';

  @override
  String get photos => 'Foto';

  @override
  String get rawData => 'Data Mentah';

  @override
  String get content => 'Konten';

  @override
  String get noSummary => 'Tidak ada ringkasan';

  @override
  String get updateOmiFirmware => 'Perbarui firmware Omi';

  @override
  String get anErrorOccurredTryAgain => 'Terjadi kesalahan. Silakan coba lagi.';

  @override
  String get welcomeBackSimple => 'Selamat datang kembali';

  @override
  String get addVocabularyDescription => 'Tambahkan kata-kata yang harus dikenali Omi selama transkripsi.';

  @override
  String get enterWordsCommaSeparated => 'Masukkan kata-kata (dipisahkan koma)';

  @override
  String get whenToReceiveDailySummary => 'Kapan menerima ringkasan harian Anda';

  @override
  String get checkingNextSevenDays => 'Memeriksa 7 hari ke depan';

  @override
  String failedToDeleteError(String error) {
    return 'Gagal menghapus: $error';
  }

  @override
  String get developerApiKeys => 'Kunci API Pengembang';

  @override
  String get noApiKeysCreateOne => 'Tidak ada kunci API. Buat satu untuk memulai.';

  @override
  String get commandRequired => '⌘ diperlukan';

  @override
  String get spaceKey => 'Spasi';

  @override
  String loadMoreRemaining(String count) {
    return 'Muat lebih banyak ($count tersisa)';
  }

  @override
  String wrappedTopPercentUser(String percentile) {
    return 'Top $percentile% Pengguna';
  }

  @override
  String get wrappedMinutes => 'menit';

  @override
  String get wrappedConversations => 'percakapan';

  @override
  String get wrappedDaysActive => 'hari aktif';

  @override
  String get wrappedYouTalkedAbout => 'Kamu membicarakan';

  @override
  String get wrappedActionItems => 'Tugas';

  @override
  String get wrappedTasksCreated => 'tugas dibuat';

  @override
  String get wrappedCompleted => 'selesai';

  @override
  String wrappedCompletionRate(String rate) {
    return '$rate% tingkat penyelesaian';
  }

  @override
  String get wrappedYourTopDays => 'Hari terbaikmu';

  @override
  String get wrappedBestMoments => 'Momen terbaik';

  @override
  String get wrappedMyBuddies => 'Teman-temanku';

  @override
  String get wrappedCouldntStopTalkingAbout => 'Tidak bisa berhenti membicarakan';

  @override
  String get wrappedShow => 'ACARA';

  @override
  String get wrappedMovie => 'FILM';

  @override
  String get wrappedBook => 'BUKU';

  @override
  String get wrappedCelebrity => 'SELEBRITI';

  @override
  String get wrappedFood => 'MAKANAN';

  @override
  String get wrappedMovieRecs => 'Rekomendasi film untuk teman';

  @override
  String get wrappedBiggest => 'Terbesar';

  @override
  String get wrappedStruggle => 'Tantangan';

  @override
  String get wrappedButYouPushedThrough => 'Tapi kamu berhasil 💪';

  @override
  String get wrappedWin => 'Kemenangan';

  @override
  String get wrappedYouDidIt => 'Kamu berhasil! 🎉';

  @override
  String get wrappedTopPhrases => 'Top 5 frasa';

  @override
  String get wrappedMins => 'mnt';

  @override
  String get wrappedConvos => 'percakapan';

  @override
  String get wrappedDays => 'hari';

  @override
  String get wrappedMyBuddiesLabel => 'TEMAN-TEMANKU';

  @override
  String get wrappedObsessionsLabel => 'OBSESI';

  @override
  String get wrappedStruggleLabel => 'TANTANGAN';

  @override
  String get wrappedWinLabel => 'KEMENANGAN';

  @override
  String get wrappedTopPhrasesLabel => 'TOP FRASA';

  @override
  String get wrappedLetsHitRewind => 'Mari kita putar balik';

  @override
  String get wrappedGenerateMyWrapped => 'Buat Wrapped Saya';

  @override
  String get wrappedProcessingDefault => 'Memproses…';

  @override
  String get wrappedCreatingYourStory => 'Membuat\ncerita 2025 kamu…';

  @override
  String get wrappedSomethingWentWrong => 'Terjadi\nkesalahan';

  @override
  String get wrappedAnErrorOccurred => 'Terjadi kesalahan';

  @override
  String get wrappedTryAgain => 'Coba Lagi';

  @override
  String get wrappedNoDataAvailable => 'Tidak ada data tersedia';

  @override
  String get wrappedOmiLifeRecap => 'Rekap Hidup Omi';

  @override
  String get wrappedSwipeUpToBegin => 'Geser ke atas untuk mulai';

  @override
  String get wrappedShareText => '2025 saya, diingat oleh Omi ✨ omi.me/wrapped';

  @override
  String get wrappedFailedToShare => 'Gagal membagikan. Silakan coba lagi.';

  @override
  String get wrappedFailedToStartGeneration => 'Gagal memulai pembuatan. Silakan coba lagi.';

  @override
  String get wrappedStarting => 'Memulai…';

  @override
  String get wrappedShare => 'Bagikan';

  @override
  String get wrappedShareYourWrapped => 'Bagikan Wrapped Kamu';

  @override
  String get wrappedMy2025 => '2025 Saya';

  @override
  String get wrappedRememberedByOmi => 'diingat oleh Omi';

  @override
  String get wrappedMostFunDay => 'Paling Seru';

  @override
  String get wrappedMostProductiveDay => 'Paling Produktif';

  @override
  String get wrappedMostIntenseDay => 'Paling Intens';

  @override
  String get wrappedFunniestMoment => 'Paling Lucu';

  @override
  String get wrappedMostCringeMoment => 'Paling Cringe';

  @override
  String get wrappedMinutesLabel => 'menit';

  @override
  String get wrappedConversationsLabel => 'percakapan';

  @override
  String get wrappedDaysActiveLabel => 'hari aktif';

  @override
  String get wrappedTasksGenerated => 'tugas dibuat';

  @override
  String get wrappedTasksCompleted => 'tugas selesai';

  @override
  String get wrappedTopFivePhrases => 'Top 5 Frasa';

  @override
  String get wrappedAGreatDay => 'Hari yang Hebat';

  @override
  String get wrappedGettingItDone => 'Menyelesaikannya';

  @override
  String get wrappedAChallenge => 'Sebuah Tantangan';

  @override
  String get wrappedAHilariousMoment => 'Momen Lucu';

  @override
  String get wrappedThatAwkwardMoment => 'Momen Canggung Itu';

  @override
  String get wrappedYouHadFunnyMoments => 'Kamu punya momen lucu tahun ini!';

  @override
  String get wrappedWeveAllBeenThere => 'Kita semua pernah di sana!';

  @override
  String get wrappedFriend => 'Teman';

  @override
  String get wrappedYourBuddy => 'Temanmu!';

  @override
  String get wrappedNotMentioned => 'Tidak disebutkan';

  @override
  String get wrappedTheHardPart => 'Bagian Sulit';

  @override
  String get wrappedPersonalGrowth => 'Pertumbuhan Pribadi';

  @override
  String get wrappedFunDay => 'Seru';

  @override
  String get wrappedProductiveDay => 'Produktif';

  @override
  String get wrappedIntenseDay => 'Intens';

  @override
  String get wrappedFunnyMomentTitle => 'Momen Lucu';

  @override
  String get wrappedCringeMomentTitle => 'Momen Cringe';

  @override
  String get wrappedYouTalkedAboutBadge => 'Kamu Berbicara Tentang';

  @override
  String get wrappedCompletedLabel => 'Selesai';

  @override
  String get wrappedMyBuddiesCard => 'Teman-temanku';

  @override
  String get wrappedBuddiesLabel => 'TEMAN';

  @override
  String get wrappedObsessionsLabelUpper => 'OBSESI';

  @override
  String get wrappedStruggleLabelUpper => 'PERJUANGAN';

  @override
  String get wrappedWinLabelUpper => 'KEMENANGAN';

  @override
  String get wrappedTopPhrasesLabelUpper => 'TOP FRASA';

  @override
  String get wrappedYourHeader => 'Harimu';

  @override
  String get wrappedTopDaysHeader => 'Terbaik';

  @override
  String get wrappedYourTopDaysBadge => 'Hari Terbaikmu';

  @override
  String get wrappedBestHeader => 'Terbaik';

  @override
  String get wrappedMomentsHeader => 'Momen';

  @override
  String get wrappedBestMomentsBadge => 'Momen Terbaik';

  @override
  String get wrappedBiggestHeader => 'Terbesar';

  @override
  String get wrappedStruggleHeader => 'Perjuangan';

  @override
  String get wrappedWinHeader => 'Kemenangan';

  @override
  String get wrappedButYouPushedThroughEmoji => 'Tapi kamu berhasil melewatinya 💪';

  @override
  String get wrappedYouDidItEmoji => 'Kamu berhasil! 🎉';

  @override
  String get wrappedHours => 'jam';

  @override
  String get wrappedActions => 'aksi';

  @override
  String get multipleSpeakersDetected => 'Beberapa pembicara terdeteksi';

  @override
  String get multipleSpeakersDescription =>
      'Sepertinya ada beberapa pembicara dalam rekaman. Pastikan Anda berada di tempat yang tenang dan coba lagi.';

  @override
  String get invalidRecordingDetected => 'Rekaman tidak valid terdeteksi';

  @override
  String get notEnoughSpeechDescription =>
      'Tidak cukup ucapan terdeteksi. Silakan berbicara lebih banyak dan coba lagi.';

  @override
  String get speechDurationDescription => 'Pastikan Anda berbicara setidaknya 5 detik dan tidak lebih dari 90.';

  @override
  String get connectionLostDescription => 'Koneksi terputus. Silakan periksa koneksi internet Anda dan coba lagi.';

  @override
  String get howToTakeGoodSample => 'Bagaimana cara membuat sampel yang baik?';

  @override
  String get goodSampleInstructions =>
      '1. Pastikan Anda berada di tempat yang tenang.\n2. Berbicara dengan jelas dan alami.\n3. Pastikan perangkat Anda dalam posisi alaminya di leher Anda.\n\nSetelah dibuat, Anda selalu dapat memperbaikinya atau membuatnya lagi.';

  @override
  String get noDeviceConnectedUseMic => 'Tidak ada perangkat yang terhubung. Mikrofon telepon akan digunakan.';

  @override
  String get doItAgain => 'Lakukan lagi';

  @override
  String get listenToSpeechProfile => 'Dengarkan profil suara saya ➡️';

  @override
  String get recognizingOthers => 'Mengenali orang lain 👀';

  @override
  String get keepGoingGreat => 'Terus lanjutkan, Anda melakukannya dengan baik';

  @override
  String get somethingWentWrongTryAgain => 'Terjadi kesalahan! Silakan coba lagi nanti.';

  @override
  String get uploadingVoiceProfile => 'Mengunggah profil suara Anda….';

  @override
  String get memorizingYourVoice => 'Mengingat suara Anda…';

  @override
  String get personalizingExperience => 'Mempersonalisasi pengalaman Anda…';

  @override
  String get keepSpeakingUntil100 => 'Terus berbicara sampai mencapai 100%.';

  @override
  String get greatJobAlmostThere => 'Kerja bagus, hampir selesai';

  @override
  String get soCloseJustLittleMore => 'Sangat dekat, sedikit lagi';

  @override
  String get notificationFrequency => 'Frekuensi Notifikasi';

  @override
  String get controlNotificationFrequency => 'Kontrol seberapa sering Omi mengirimkan notifikasi proaktif kepada Anda.';

  @override
  String get yourScore => 'Skor Anda';

  @override
  String get dailyScoreBreakdown => 'Rincian Skor Harian';

  @override
  String get todaysScore => 'Skor Hari Ini';

  @override
  String get tasksCompleted => 'Tugas Selesai';

  @override
  String get completionRate => 'Tingkat Penyelesaian';

  @override
  String get howItWorks => 'Cara kerjanya';

  @override
  String get dailyScoreExplanation =>
      'Skor harian Anda berdasarkan penyelesaian tugas. Selesaikan tugas Anda untuk meningkatkan skor!';

  @override
  String get notificationFrequencyDescription =>
      'Kontrol seberapa sering Omi mengirimkan notifikasi dan pengingat proaktif.';

  @override
  String get sliderOff => 'Mati';

  @override
  String get sliderMax => 'Maks.';

  @override
  String summaryGeneratedFor(String date) {
    return 'Ringkasan dibuat untuk $date';
  }

  @override
  String get failedToGenerateSummary => 'Gagal membuat ringkasan. Pastikan Anda memiliki percakapan untuk hari itu.';

  @override
  String get recap => 'Rekap';

  @override
  String deleteQuoted(String name) {
    return 'Hapus \"$name\"';
  }

  @override
  String moveConversationsTo(int count) {
    return 'Pindahkan $count percakapan ke:';
  }

  @override
  String get noFolder => 'Tanpa folder';

  @override
  String get removeFromAllFolders => 'Hapus dari semua folder';

  @override
  String get searchAppsPlaceholder => 'Cari 1500+ Aplikasi';

  @override
  String get filters => 'Filter';

  @override
  String get frequencyOff => 'Mati';

  @override
  String get frequencyMinimal => 'Minimal';

  @override
  String get frequencyLow => 'Rendah';

  @override
  String get frequencyBalanced => 'Seimbang';

  @override
  String get frequencyHigh => 'Tinggi';

  @override
  String get frequencyMaximum => 'Maksimal';

  @override
  String get frequencyDescOff => 'Tidak ada notifikasi proaktif';

  @override
  String get frequencyDescMinimal => 'Hanya hal mendesak, sekitar 1–3 sehari';

  @override
  String get frequencyDescLow => 'Hanya hal penting, sekitar 3–5 sehari';

  @override
  String get frequencyDescBalanced => 'Saran yang berguna, sekitar 5–8 sehari';

  @override
  String get frequencyDescHigh => 'Lebih banyak saran, sekitar 6–9 sehari';

  @override
  String get frequencyDescMaximum => 'Setiap koneksi yang berguna, hingga 9 sehari';

  @override
  String get clearChatQuestion => 'Hapus obrolan?';

  @override
  String get syncingMessages => 'Menyinkronkan pesan dengan server…';

  @override
  String get chatAppsTitle => 'Aplikasi Obrolan';

  @override
  String get selectApp => 'Pilih Aplikasi';

  @override
  String get noChatAppsEnabled =>
      'Tidak ada aplikasi obrolan yang diaktifkan.\nKetuk \"Aktifkan Aplikasi\" untuk menambahkan.';

  @override
  String get disable => 'Nonaktifkan';

  @override
  String get photoLibrary => 'Galeri Foto';

  @override
  String get chooseFile => 'Pilih File';

  @override
  String get connectAiAssistantsToYourData => 'Hubungkan asisten AI ke data Anda';

  @override
  String get oAuth => 'OAuth';

  @override
  String get trackYourGoalsOnHomepage => 'Lacak tujuan pribadi Anda di beranda';

  @override
  String get deleteRecording => 'Hapus Rekaman';

  @override
  String get thisCannotBeUndone => 'Tindakan ini tidak dapat dibatalkan.';

  @override
  String get sdCard => 'Kartu SD';

  @override
  String get fromSd => 'Dari SD';

  @override
  String get limitless => 'Limitless';

  @override
  String get syncingStatus => 'Menyinkronkan';

  @override
  String get failedStatus => 'Gagal';

  @override
  String etaLabel(String time) {
    return 'ETA: $time';
  }

  @override
  String get phone => 'Ponsel';

  @override
  String get cancelSync => 'Batalkan Sinkronisasi';

  @override
  String get cancelSyncMessage =>
      'Apakah Anda yakin ingin membatalkan sinkronisasi? Ini akan menghentikan transfer data yang sedang berlangsung.';

  @override
  String get syncCancelled => 'Sinkronisasi dibatalkan';

  @override
  String get deleteProcessedFiles => 'Hapus File yang Diproses';

  @override
  String get processedFilesDeleted => 'File yang diproses dihapus';

  @override
  String get deviceNotResponding => 'Perangkat tidak merespons. Silakan coba lagi.';

  @override
  String get sdCardProcessing => 'Memproses Kartu SD';

  @override
  String sdCardProcessingMessage(int count) {
    return 'Memproses $count rekaman. File akan dihapus dari kartu SD setelahnya.';
  }

  @override
  String get process => 'Proses';

  @override
  String get processingFailed => 'Pemrosesan Gagal';

  @override
  String get downloadingFromSdCard => 'Mengunduh dari Kartu SD';

  @override
  String conversationsCreated(int count) {
    return '$count percakapan dibuat';
  }

  @override
  String get internetRequired => 'Diperlukan internet';

  @override
  String get processAudio => 'Proses audio';

  @override
  String get start => 'Mulai';

  @override
  String get noRecordings => 'Tidak ada rekaman';

  @override
  String get audioFromOmiWillAppearHere => 'Audio dari perangkat Omi Anda akan muncul di sini';

  @override
  String get deleteProcessed => 'Hapus yang Diproses';

  @override
  String get tryDifferentFilter => 'Coba filter lain';

  @override
  String get recordings => 'Rekaman';

  @override
  String get enableRemindersAccess => 'Aktifkan akses Pengingat di Pengaturan untuk menggunakan Pengingat Apple';

  @override
  String todayAtTime(String time) {
    return 'Hari ini pukul $time';
  }

  @override
  String yesterdayAtTime(String time) {
    return 'Kemarin pukul $time';
  }

  @override
  String get lessThanAMinute => 'Kurang dari satu menit';

  @override
  String estimatedMinutes(int count) {
    return '~$count menit';
  }

  @override
  String estimatedHours(int count) {
    return '~$count jam';
  }

  @override
  String estimatedTimeRemaining(String time) {
    return 'Perkiraan: $time tersisa';
  }

  @override
  String get summarizingConversation => 'Meringkas percakapan…\nIni mungkin memerlukan beberapa detik';

  @override
  String get resummarizingConversation => 'Meringkas ulang percakapan…\nIni mungkin memerlukan beberapa detik';

  @override
  String get nothingInterestingRetry => 'Tidak ada yang menarik ditemukan,\ningin mencoba lagi?';

  @override
  String get noSummaryForConversation => 'Tidak ada ringkasan tersedia\nuntuk percakapan ini.';

  @override
  String get unknownLocation => 'Lokasi tidak dikenal';

  @override
  String get couldNotLoadMap => 'Tidak dapat memuat peta';

  @override
  String get triggerConversationIntegration => 'Picu integrasi pembuatan percakapan';

  @override
  String get webhookUrlNotSet => 'URL Webhook belum diatur';

  @override
  String get setWebhookUrlInSettings =>
      'Silakan atur URL webhook di pengaturan pengembang untuk menggunakan fitur ini.';

  @override
  String get sendWebUrl => 'Kirim URL web';

  @override
  String get sendTranscript => 'Kirim transkrip';

  @override
  String get sendSummary => 'Kirim ringkasan';

  @override
  String get debugModeDetected => 'Mode debug terdeteksi';

  @override
  String get performanceReduced => 'Kinerja mungkin berkurang';

  @override
  String autoClosingInSeconds(int seconds) {
    return 'Menutup otomatis dalam $seconds detik';
  }

  @override
  String get modelRequired => 'Model diperlukan';

  @override
  String get downloadWhisperModel => 'Unduh model whisper untuk menggunakan transkripsi di perangkat';

  @override
  String get deviceNotCompatible => 'Perangkat Anda tidak kompatibel dengan transkripsi di perangkat';

  @override
  String get deviceRequirements => 'Perangkat Anda tidak memenuhi persyaratan untuk transkripsi di perangkat.';

  @override
  String get willLikelyCrash => 'Mengaktifkan ini kemungkinan akan menyebabkan aplikasi crash atau freeze.';

  @override
  String get transcriptionSlowerLessAccurate => 'Transkripsi akan jauh lebih lambat dan kurang akurat.';

  @override
  String get proceedAnyway => 'Lanjutkan saja';

  @override
  String get olderDeviceDetected => 'Perangkat Lama Terdeteksi';

  @override
  String get onDeviceSlower => 'Transkripsi di perangkat mungkin lebih lambat di perangkat ini.';

  @override
  String get batteryUsageHigher => 'Penggunaan baterai akan lebih tinggi daripada transkripsi cloud.';

  @override
  String get considerOmiCloud => 'Pertimbangkan untuk menggunakan Omi Cloud untuk kinerja yang lebih baik.';

  @override
  String get highResourceUsage => 'Penggunaan Sumber Daya Tinggi';

  @override
  String get onDeviceIntensive => 'Transkripsi di perangkat membutuhkan komputasi intensif.';

  @override
  String get batteryDrainIncrease => 'Penggunaan baterai akan meningkat secara signifikan.';

  @override
  String get deviceMayWarmUp => 'Perangkat mungkin menjadi panas selama penggunaan yang lama.';

  @override
  String get speedAccuracyLower => 'Kecepatan dan akurasi mungkin lebih rendah daripada model Cloud.';

  @override
  String get cloudProvider => 'Penyedia Cloud';

  @override
  String get viewUsage => 'Lihat penggunaan';

  @override
  String get localProcessingInfo =>
      'Audio diproses secara lokal. Bekerja offline, lebih privat, tetapi menggunakan lebih banyak baterai.';

  @override
  String get model => 'Model';

  @override
  String get performanceWarning => 'Peringatan Kinerja';

  @override
  String get largeModelWarning =>
      'Model ini besar dan mungkin menyebabkan aplikasi crash atau berjalan sangat lambat di perangkat seluler.\n\n\"small\" atau \"base\" disarankan.';

  @override
  String get usingNativeIosSpeech => 'Menggunakan Pengenalan Suara iOS Asli';

  @override
  String get noModelDownloadRequired =>
      'Mesin ucapan bawaan perangkat Anda akan digunakan. Tidak perlu mengunduh model.';

  @override
  String get modelReady => 'Model Siap';

  @override
  String get redownload => 'Unduh Ulang';

  @override
  String get doNotCloseApp => 'Jangan tutup aplikasi.';

  @override
  String get downloading => 'Mengunduh…';

  @override
  String get downloadModel => 'Unduh model';

  @override
  String estimatedSize(String size) {
    return 'Perkiraan Ukuran: ~$size MB';
  }

  @override
  String availableSpace(String space) {
    return 'Ruang Tersedia: $space';
  }

  @override
  String get notEnoughSpace => 'Peringatan: Ruang tidak cukup!';

  @override
  String get download => 'Unduh';

  @override
  String downloadError(String error) {
    return 'Error unduhan: $error';
  }

  @override
  String get cancelled => 'Dibatalkan';

  @override
  String get deviceNotCompatibleTitle => 'Perangkat Tidak Kompatibel';

  @override
  String get deviceNotMeetRequirements => 'Perangkat Anda tidak memenuhi persyaratan untuk transkripsi di perangkat.';

  @override
  String get transcriptionSlowerOnDevice => 'Transkripsi di perangkat mungkin lebih lambat di perangkat ini.';

  @override
  String get computationallyIntensive => 'Transkripsi di perangkat memerlukan komputasi intensif.';

  @override
  String get batteryDrainSignificantly => 'Pengurasan baterai akan meningkat secara signifikan.';

  @override
  String get audioProcessedLocally =>
      'Audio diproses secara lokal. Bekerja offline, lebih privat, tetapi menggunakan lebih banyak baterai.';

  @override
  String get languageLabel => 'Bahasa';

  @override
  String get modelLabel => 'Model';

  @override
  String get modelTooLargeWarning =>
      'Model ini besar dan dapat menyebabkan aplikasi crash atau berjalan sangat lambat di perangkat seluler.\n\nsmall atau base disarankan.';

  @override
  String get nativeEngineNoDownload => 'Mesin suara asli perangkat Anda akan digunakan. Tidak perlu mengunduh model.';

  @override
  String modelReadyWithName(String model) {
    return 'Model Siap ($model)';
  }

  @override
  String get reDownload => 'Unduh ulang';

  @override
  String downloadingModelProgress(String model, String received, String total) {
    return 'Mengunduh $model: $received / $total MB';
  }

  @override
  String preparingModel(String model) {
    return 'Menyiapkan $model…';
  }

  @override
  String downloadErrorWithMessage(String error) {
    return 'Error unduhan: $error';
  }

  @override
  String estimatedSizeWithValue(String size) {
    return 'Perkiraan Ukuran: ~$size MB';
  }

  @override
  String availableSpaceWithValue(String space) {
    return 'Ruang Tersedia: $space';
  }

  @override
  String get omiTranscriptionOptimized =>
      'Transkripsi langsung Omi dibuat untuk percakapan real-time dan menandai siapa mengatakan apa.';

  @override
  String get reset => 'Reset';

  @override
  String get useTemplateFrom => 'Gunakan template dari';

  @override
  String get selectProviderTemplate => 'Pilih template penyedia…';

  @override
  String get quicklyPopulateResponse => 'Isi cepat dengan format respons penyedia yang dikenal';

  @override
  String get quicklyPopulateRequest => 'Isi cepat dengan format permintaan penyedia yang dikenal';

  @override
  String get invalidJsonError => 'JSON Tidak Valid';

  @override
  String downloadModelWithName(String model) {
    return 'Unduh Model ($model)';
  }

  @override
  String modelNameWithFile(String model) {
    return 'Model: $model';
  }

  @override
  String get device => 'Perangkat';

  @override
  String get chatAssistantsTitle => 'Asisten Obrolan';

  @override
  String get permissionReadConversations => 'Baca Percakapan';

  @override
  String get permissionReadMemories => 'Baca Kenangan';

  @override
  String get permissionReadTasks => 'Baca Tugas';

  @override
  String get permissionCreateConversations => 'Buat Percakapan';

  @override
  String get permissionCreateMemories => 'Buat Kenangan';

  @override
  String get permissionTypeAccess => 'Akses';

  @override
  String get permissionTypeCreate => 'Buat';

  @override
  String get permissionTypeTrigger => 'Pemicu';

  @override
  String get permissionDescReadConversations => 'Aplikasi ini dapat mengakses percakapan Anda.';

  @override
  String get permissionDescReadMemories => 'Aplikasi ini dapat mengakses kenangan Anda.';

  @override
  String get permissionDescReadTasks => 'Aplikasi ini dapat mengakses tugas Anda.';

  @override
  String get permissionDescCreateConversations => 'Aplikasi ini dapat membuat percakapan baru.';

  @override
  String get permissionDescCreateMemories => 'Aplikasi ini dapat membuat kenangan baru.';

  @override
  String get realtimeListening => 'Mendengarkan Realtime';

  @override
  String get setupCompleted => 'Selesai';

  @override
  String get pleaseSelectRating => 'Silakan pilih peringkat';

  @override
  String get writeReviewOptional => 'Tulis ulasan (opsional)';

  @override
  String get setupQuestionsIntro => 'Beberapa pertanyaan singkat untuk membantu kami mempersonalisasi pengalaman Anda';

  @override
  String get setupQuestionProfession => '1. Apa profesi kamu?';

  @override
  String get setupQuestionUsage => '2. Di mana kamu berencana menggunakan Omi?';

  @override
  String get setupQuestionAge => '3. Berapa usiamu?';

  @override
  String get setupAnswerAllQuestions => 'Kamu belum menjawab semua pertanyaan! 🥺';

  @override
  String get setupSkipHelp => 'Lewati, saya tidak ingin membantu :C';

  @override
  String get professionEntrepreneur => 'Pengusaha';

  @override
  String get professionSoftwareEngineer => 'Insinyur Perangkat Lunak';

  @override
  String get professionProductManager => 'Manajer Produk';

  @override
  String get professionExecutive => 'Eksekutif';

  @override
  String get professionSales => 'Penjualan';

  @override
  String get professionStudent => 'Pelajar';

  @override
  String get usageAtWork => 'Di tempat kerja';

  @override
  String get usageIrlEvents => 'Acara IRL';

  @override
  String get usageOnline => 'Daring';

  @override
  String get usageSocialSettings => 'Dalam lingkungan sosial';

  @override
  String get usageEverywhere => 'Di mana saja';

  @override
  String get customBackendUrlTitle => 'URL Backend Kustom';

  @override
  String get backendUrlLabel => 'URL Backend';

  @override
  String get saveUrlButton => 'Simpan URL';

  @override
  String get enterBackendUrlError => 'Masukkan URL backend';

  @override
  String get urlMustEndWithSlashError => 'URL harus diakhiri dengan \"/\"';

  @override
  String get invalidUrlError => 'Masukkan URL yang valid';

  @override
  String get backendUrlSavedSuccess => 'URL backend berhasil disimpan!';

  @override
  String get signInTitle => 'Masuk';

  @override
  String get signInButton => 'Masuk';

  @override
  String get enterEmailError => 'Masukkan email Anda';

  @override
  String get invalidEmailError => 'Masukkan email yang valid';

  @override
  String get enterPasswordError => 'Masukkan kata sandi Anda';

  @override
  String get passwordMinLengthError => 'Kata sandi harus minimal 8 karakter';

  @override
  String get signInSuccess => 'Berhasil masuk!';

  @override
  String get alreadyHaveAccountLogin => 'Sudah punya akun? Masuk';

  @override
  String get emailLabel => 'Email';

  @override
  String get passwordLabel => 'Kata sandi';

  @override
  String get createAccountTitle => 'Buat Akun';

  @override
  String get nameLabel => 'Nama';

  @override
  String get repeatPasswordLabel => 'Ulangi Kata Sandi';

  @override
  String get signUpButton => 'Daftar';

  @override
  String get enterNameError => 'Masukkan nama Anda';

  @override
  String get passwordsDoNotMatch => 'Kata sandi tidak cocok';

  @override
  String get signUpSuccess => 'Pendaftaran berhasil!';

  @override
  String get loadingKnowledgeGraph => 'Memuat Graf Pengetahuan…';

  @override
  String get noKnowledgeGraphYet => 'Belum ada graf pengetahuan';

  @override
  String get buildingKnowledgeGraphFromMemories => 'Membangun graf pengetahuan dari kenangan…';

  @override
  String get knowledgeGraphWillBuildAutomatically =>
      'Graf pengetahuan Anda akan dibangun secara otomatis saat Anda membuat kenangan baru.';

  @override
  String get buildGraphButton => 'Bangun Graf';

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
  String get submitReply => 'Kirim Balasan';

  @override
  String get editYourReply => 'Edit Balasan Anda';

  @override
  String get replyToReview => 'Balas Ulasan';

  @override
  String get rateAndReviewThisApp => 'Beri peringkat dan ulasan aplikasi ini';

  @override
  String get noChangesInReview => 'Tidak ada perubahan pada ulasan untuk diperbarui.';

  @override
  String get cantRateWithoutInternet => 'Tidak dapat menilai aplikasi tanpa koneksi internet.';

  @override
  String get appAnalytics => 'Analitik Aplikasi';

  @override
  String get learnMoreLink => 'pelajari lebih lanjut';

  @override
  String get moneyEarned => 'Uang yang diperoleh';

  @override
  String get writeYourReply => 'Tulis balasan Anda…';

  @override
  String get replySentSuccessfully => 'Balasan berhasil dikirim';

  @override
  String failedToSendReply(String error) {
    return 'Gagal mengirim balasan: $error';
  }

  @override
  String get send => 'Kirim';

  @override
  String starFilter(int count) {
    return '$count Bintang';
  }

  @override
  String get noReviewsFound => 'Tidak Ada Ulasan Ditemukan';

  @override
  String get editReply => 'Edit Balasan';

  @override
  String get reply => 'Balas';

  @override
  String starFilterLabel(int count) {
    return '$count bintang';
  }

  @override
  String get sharePublicLink => 'Bagikan tautan publik';

  @override
  String get connectedKnowledgeData => 'Data pengetahuan terhubung';

  @override
  String get enterName => 'Masukkan nama';

  @override
  String get goal => 'TUJUAN';

  @override
  String get tapToTrackThisGoal => 'Ketuk untuk melacak tujuan ini';

  @override
  String get tapToSetAGoal => 'Ketuk untuk menetapkan tujuan';

  @override
  String get processedConversations => 'Percakapan yang Diproses';

  @override
  String get updatedConversations => 'Percakapan yang Diperbarui';

  @override
  String get newConversations => 'Percakapan Baru';

  @override
  String get summaryTemplate => 'Template Ringkasan';

  @override
  String get suggestedTemplates => 'Template yang Disarankan';

  @override
  String get otherTemplates => 'Template Lainnya';

  @override
  String get availableTemplates => 'Template yang Tersedia';

  @override
  String get getCreative => 'Jadilah Kreatif';

  @override
  String get defaultLabel => 'Bawaan';

  @override
  String get lastUsedLabel => 'Terakhir Digunakan';

  @override
  String get setDefaultApp => 'Atur Aplikasi Default';

  @override
  String setDefaultAppContent(String appName) {
    return 'Atur $appName sebagai aplikasi ringkasan default Anda?\n\nAplikasi ini akan otomatis digunakan untuk semua ringkasan percakapan di masa depan.';
  }

  @override
  String get setDefaultButton => 'Atur Default';

  @override
  String setAsDefaultSuccess(String appName) {
    return '$appName diatur sebagai aplikasi ringkasan default';
  }

  @override
  String get createCustomTemplate => 'Buat Template Kustom';

  @override
  String get allTemplates => 'Semua Template';

  @override
  String failedToInstallApp(String appName) {
    return 'Gagal menginstal $appName. Silakan coba lagi.';
  }

  @override
  String errorInstallingApp(String appName, String error) {
    return 'Error menginstal $appName: $error';
  }

  @override
  String tagSpeaker(int speakerId) {
    return 'Tandai Pembicara $speakerId';
  }

  @override
  String get personNameAlreadyExists => 'Nama ini sudah ada';

  @override
  String get selectYouFromList => 'Pilih Anda dari daftar';

  @override
  String get enterPersonsName => 'Masukkan Nama Orang';

  @override
  String get addPerson => 'Tambah Orang';

  @override
  String tagOtherSegmentsFromSpeaker(int selected, int total) {
    return 'Tandai segmen lain dari pembicara ini ($selected/$total)';
  }

  @override
  String get tagOtherSegments => 'Tandai segmen lain';

  @override
  String get managePeople => 'Kelola Orang';

  @override
  String get shareViaSms => 'Bagikan via SMS';

  @override
  String get selectContactsToShareSummary => 'Pilih kontak untuk membagikan ringkasan percakapan Anda';

  @override
  String get searchContactsHint => 'Cari kontak';

  @override
  String contactsSelectedCount(int count) {
    return '$count dipilih';
  }

  @override
  String get clearAllSelection => 'Hapus semua';

  @override
  String get selectContactsToShare => 'Pilih kontak untuk dibagikan';

  @override
  String shareWithContactCount(int count) {
    return 'Bagikan dengan $count kontak';
  }

  @override
  String shareWithContactsCount(int count) {
    return 'Bagikan dengan $count kontak';
  }

  @override
  String get contactsPermissionRequired => 'Izin kontak diperlukan';

  @override
  String get contactsPermissionRequiredForSms => 'Izin kontak diperlukan untuk berbagi melalui SMS';

  @override
  String get grantContactsPermissionForSms => 'Harap berikan izin kontak untuk berbagi melalui SMS';

  @override
  String get noContactsWithPhoneNumbers => 'Tidak ditemukan kontak dengan nomor telepon';

  @override
  String get noContactsMatchSearch => 'Tidak ada kontak yang cocok dengan pencarian Anda';

  @override
  String get failedToLoadContacts => 'Gagal memuat kontak';

  @override
  String get failedToPrepareConversationForSharing => 'Gagal menyiapkan percakapan untuk dibagikan. Silakan coba lagi.';

  @override
  String get couldNotOpenSmsApp => 'Tidak dapat membuka aplikasi SMS. Silakan coba lagi.';

  @override
  String heresWhatWeDiscussed(String link) {
    return 'Ini yang baru saja kita bahas: $link';
  }

  @override
  String itemCopiedToClipboard(String item) {
    return '$item disalin ke papan klip';
  }

  @override
  String connectingToDeviceName(String deviceName) {
    return 'Menghubungkan ke $deviceName...';
  }

  @override
  String connectToDeviceName(String deviceName) {
    return 'Hubungkan ke $deviceName';
  }

  @override
  String get recordingDetails => 'Detail Rekaman';

  @override
  String get storageLocationSdCard => 'Kartu SD';

  @override
  String get storageLocationLimitlessPendant => 'Limitless Pendant';

  @override
  String get storageLocationPhone => 'Ponsel';

  @override
  String get storageLocationPhoneMemory => 'Ponsel (Memori)';

  @override
  String storedOnDevice(String deviceName) {
    return 'Tersimpan di $deviceName';
  }

  @override
  String get transferring => 'Mentransfer…';

  @override
  String get transferRequired => 'Transfer Diperlukan';

  @override
  String get downloadingAudioFromSdCard => 'Mengunduh audio dari kartu SD perangkat Anda';

  @override
  String get transferRequiredDescription => 'Rekaman ini perlu ditransfer ke ponsel Anda sebelum dapat diputar.';

  @override
  String get cancelTransfer => 'Batalkan Transfer';

  @override
  String get transferToPhone => 'Transfer ke Ponsel';

  @override
  String get privateAndSecureOnDevice => 'Disimpan di ponsel ini';

  @override
  String get recordingInfo => 'Info Rekaman';

  @override
  String get transferInProgress => 'Transfer sedang berlangsung…';

  @override
  String get shareRecording => 'Bagikan rekaman';

  @override
  String get deleteRecordingConfirmation => 'Tindakan ini tidak dapat dibatalkan.';

  @override
  String get recordingIdLabel => 'ID Rekaman';

  @override
  String get dateTimeLabel => 'Tanggal & Waktu';

  @override
  String get durationLabel => 'Durasi';

  @override
  String get audioFormatLabel => 'Format Audio';

  @override
  String get storageLocationLabel => 'Lokasi Penyimpanan';

  @override
  String get estimatedSizeLabel => 'Perkiraan ukuran';

  @override
  String get deviceModelLabel => 'Model Perangkat';

  @override
  String get deviceIdLabel => 'ID Perangkat';

  @override
  String get statusLabel => 'Status';

  @override
  String get statusProcessed => 'Diproses';

  @override
  String get statusUnprocessed => 'Belum diproses';

  @override
  String get transferCompleteMessage => 'Transfer selesai. Anda sekarang dapat memutar rekaman ini.';

  @override
  String transferFailedMessage(String error) {
    return 'Transfer gagal: $error';
  }

  @override
  String get transferCancelled => 'Transfer dibatalkan';

  @override
  String get bluetoothSyncEnabled => 'Sinkronisasi Bluetooth diaktifkan';

  @override
  String get bluetooth => 'Bluetooth';

  @override
  String get bleSpeed => '~30 KB/s via BLE';

  @override
  String get bluetoothMethodDescription =>
      'Menggunakan koneksi Bluetooth Low Energy standar. Lebih lambat tetapi tidak mempengaruhi koneksi WiFi Anda.';

  @override
  String get selected => 'Dipilih';

  @override
  String get selectOption => 'Pilih';

  @override
  String get lowBatteryAlertTitle => 'Peringatan Baterai Lemah';

  @override
  String lowBatteryAlertBody(int level) {
    return 'Baterai Anda di $level%. Saatnya mengisi ulang! 🔋';
  }

  @override
  String get batteryFullyChargedTitle => 'Omi sudah terisi penuh';

  @override
  String get batteryFullyChargedBody => 'Perangkat Omi Anda sudah terisi penuh. Silakan cabut kabelnya!';

  @override
  String get deviceDisconnectedNotificationTitle => 'Perangkat Omi Anda Terputus';

  @override
  String get deviceDisconnectedNotificationBody => 'Silakan sambungkan kembali untuk terus menggunakan Omi.';

  @override
  String get firmwareUpdateAvailable => 'Pembaruan Firmware Tersedia';

  @override
  String firmwareUpdateAvailableDescription(String version) {
    return 'Pembaruan firmware baru ($version) tersedia untuk perangkat Omi Anda. Apakah Anda ingin memperbarui sekarang?';
  }

  @override
  String get later => 'Nanti';

  @override
  String get appDeletedSuccessfully => 'Aplikasi berhasil dihapus';

  @override
  String get appDeleteFailed => 'Gagal menghapus aplikasi. Silakan coba lagi nanti.';

  @override
  String get appVisibilityChangedSuccessfully =>
      'Visibilitas aplikasi berhasil diubah. Mungkin memerlukan beberapa menit untuk diterapkan.';

  @override
  String get errorActivatingAppIntegration =>
      'Kesalahan saat mengaktifkan aplikasi. Jika ini adalah aplikasi integrasi, pastikan pengaturan sudah selesai.';

  @override
  String get errorUpdatingAppStatus => 'Terjadi kesalahan saat memperbarui status aplikasi.';

  @override
  String get calculatingETA => 'Menghitung…';

  @override
  String aboutMinutesRemaining(int minutes) {
    return 'Sekitar $minutes menit tersisa';
  }

  @override
  String get aboutAMinuteRemaining => 'Sekitar satu menit tersisa';

  @override
  String get almostDone => 'Hampir selesai…';

  @override
  String get omiSays => 'Omi says';

  @override
  String get analyzingYourData => 'Menganalisis data Anda…';

  @override
  String migratingToProtection(String level) {
    return 'Migrasi ke perlindungan $level…';
  }

  @override
  String get noDataToMigrateFinalizing => 'Tidak ada data untuk dimigrasi. Menyelesaikan…';

  @override
  String migratingItemsProgress(String itemType, int percentage) {
    return 'Migrating $itemType… $percentage%';
  }

  @override
  String get allObjectsMigratedFinalizing => 'Semua objek berhasil dimigrasi. Menyelesaikan…';

  @override
  String get migrationErrorOccurred => 'Terjadi kesalahan selama migrasi. Silakan coba lagi.';

  @override
  String get migrationComplete => 'Migrasi selesai.';

  @override
  String dataProtectedWithSettings(String level) {
    return 'Data Anda kini dilindungi dengan pengaturan $level yang baru.';
  }

  @override
  String get chatsLowercase => 'obrolan';

  @override
  String get dataLowercase => 'data';

  @override
  String get fallNotificationTitle => 'Aduh';

  @override
  String get fallNotificationBody => 'Apakah kamu jatuh?';

  @override
  String get importantConversationTitle => 'Percakapan Penting';

  @override
  String get importantConversationBody =>
      'Anda baru saja melakukan percakapan penting. Ketuk untuk membagikan ringkasan.';

  @override
  String get templateName => 'Nama Template';

  @override
  String get templateNameHint => 'mis., Pengekstrak Tugas Rapat';

  @override
  String get nameMustBeAtLeast3Characters => 'Nama harus minimal 3 karakter';

  @override
  String get conversationPromptHint =>
      'mis., Ekstrak tugas, keputusan yang dibuat, dan poin penting dari percakapan yang diberikan.';

  @override
  String get pleaseEnterAppPrompt => 'Silakan masukkan prompt aplikasi';

  @override
  String get promptMustBeAtLeast10Characters => 'Prompt harus minimal 10 karakter';

  @override
  String get anyoneCanDiscoverTemplate => 'Siapa saja dapat menemukan template';

  @override
  String get onlyYouCanUseTemplate => 'Hanya Anda yang dapat menggunakan template';

  @override
  String get generatingDescription => 'Menghasilkan deskripsi…';

  @override
  String get creatingAppIcon => 'Membuat ikon aplikasi…';

  @override
  String get installingApp => 'Menginstal aplikasi…';

  @override
  String get appCreatedAndInstalled => 'Aplikasi dibuat dan diinstal';

  @override
  String get appCreatedSuccessfully => 'Aplikasi berhasil dibuat';

  @override
  String get failedToCreateApp => 'Gagal membuat aplikasi';

  @override
  String get addAppSelectCoreCapability => 'Pilih kemampuan inti';

  @override
  String get addAppSelectPaymentPlan => 'Pilih paket pembayaran';

  @override
  String get addAppSelectCapability => 'Pilih kemampuan';

  @override
  String get addAppSelectLogo => 'Pilih logo';

  @override
  String get addAppEnterChatPrompt => 'Masukkan prompt chat';

  @override
  String get addAppEnterConversationPrompt => 'Masukkan prompt percakapan';

  @override
  String get addAppSelectTriggerEvent => 'Pilih event pemicu';

  @override
  String get addAppEnterWebhookUrl => 'Masukkan URL webhook';

  @override
  String get addAppSelectCategory => 'Pilih kategori';

  @override
  String get addAppFillRequiredFields => 'Harap isi semua bidang yang diperlukan';

  @override
  String get addAppUpdatedSuccess => 'Aplikasi berhasil diperbarui';

  @override
  String get addAppUpdateFailed => 'Gagal memperbarui aplikasi';

  @override
  String get addAppSubmittedSuccess => 'Aplikasi berhasil dikirim';

  @override
  String addAppErrorOpeningFilePicker(String message) {
    return 'Kesalahan membuka pemilih file: $message';
  }

  @override
  String addAppErrorSelectingImage(String error) {
    return 'Kesalahan memilih gambar: $error';
  }

  @override
  String get addAppPhotosPermissionDenied => 'Izin foto ditolak';

  @override
  String get addAppErrorSelectingImageRetry => 'Kesalahan memilih gambar. Silakan coba lagi.';

  @override
  String addAppErrorSelectingThumbnail(String error) {
    return 'Kesalahan memilih thumbnail: $error';
  }

  @override
  String get addAppErrorSelectingThumbnailRetry => 'Kesalahan memilih thumbnail. Silakan coba lagi.';

  @override
  String get addAppCapabilityConflictWithPersona => 'Kemampuan ini berkonflik dengan persona';

  @override
  String get addAppPersonaConflictWithCapabilities => 'Persona berkonflik dengan kemampuan yang dipilih';

  @override
  String get paymentFailedToFetchCountries => 'Gagal mengambil daftar negara';

  @override
  String get paymentFailedToSetDefault => 'Gagal mengatur metode pembayaran default';

  @override
  String get paymentFailedToSavePaypal => 'Gagal menyimpan PayPal';

  @override
  String get paypalEmailHint => 'Email PayPal';

  @override
  String get paypalMeLinkHint => 'Link PayPal.me';

  @override
  String get paymentMethodStripe => 'Stripe';

  @override
  String get paymentMethodPayPal => 'PayPal';

  @override
  String get paymentStatusActive => 'Aktif';

  @override
  String get paymentStatusConnected => 'Terhubung';

  @override
  String get paymentStatusNotConnected => 'Tidak Terhubung';

  @override
  String get paymentAppCost => 'Biaya Aplikasi';

  @override
  String get paymentEnterValidAmount => 'Masukkan jumlah yang valid';

  @override
  String get paymentEnterAmountGreaterThanZero => 'Masukkan jumlah lebih dari nol';

  @override
  String get paymentPlan => 'Paket Pembayaran';

  @override
  String get paymentNoneSelected => 'Tidak ada yang dipilih';

  @override
  String get aiGenPleaseEnterDescription => 'Silakan masukkan deskripsi';

  @override
  String get aiGenCreatingAppIcon => 'Membuat ikon aplikasi…';

  @override
  String aiGenErrorOccurredWithDetails(String message) {
    return 'Terjadi kesalahan: $message';
  }

  @override
  String get aiGenAppCreatedSuccessfully => 'Aplikasi berhasil dibuat';

  @override
  String get aiGenFailedToCreateApp => 'Gagal membuat aplikasi';

  @override
  String get aiGenErrorWhileCreatingApp => 'Kesalahan saat membuat aplikasi';

  @override
  String get aiGenFailedToGenerateApp => 'Gagal menghasilkan aplikasi';

  @override
  String get aiGenFailedToRegenerateIcon => 'Gagal menghasilkan ulang ikon';

  @override
  String get aiGenPleaseGenerateAppFirst => 'Silakan buat aplikasi terlebih dahulu';

  @override
  String get nextButton => 'Selanjutnya';

  @override
  String get connectOmiDevice => 'Hubungkan Perangkat Omi';

  @override
  String planSwitchingDescriptionWithTitle(String title) {
    return 'Anda dijadwalkan untuk beralih ke paket $title pada periode penagihan berikutnya.';
  }

  @override
  String get planUpgradeScheduledMessage => 'Upgrade paket Anda dijadwalkan untuk periode penagihan berikutnya.';

  @override
  String get couldNotSchedulePlanChange => 'Tidak dapat menjadwalkan perubahan paket. Silakan coba lagi.';

  @override
  String get subscriptionReactivatedDefault => 'Langganan Anda telah diaktifkan kembali.';

  @override
  String get subscriptionSuccessfulCharged => 'Langganan berhasil diproses.';

  @override
  String get couldNotProcessSubscription => 'Tidak dapat memproses langganan. Silakan coba lagi.';

  @override
  String get couldNotLaunchUpgradePage => 'Tidak dapat membuka halaman upgrade. Silakan coba lagi.';

  @override
  String get transcriptionJsonPlaceholder => 'Placeholder JSON transkripsi';

  @override
  String get transcriptionSourceOmi => 'Sumber Transkripsi: Omi';

  @override
  String get pricePlaceholder => 'Harga';

  @override
  String importErrorOpeningFilePicker(String message) {
    return 'Kesalahan membuka pemilih file: $message';
  }

  @override
  String importErrorGeneric(String error) {
    return 'Kesalahan: $error';
  }

  @override
  String get mergeConversationsSuccessTitle => 'Percakapan Digabungkan';

  @override
  String mergeConversationsSuccessBody(int count) {
    return '$count percakapan berhasil digabungkan';
  }

  @override
  String get actionItemReminderTitle => 'Pengingat Item Tindakan';

  @override
  String deviceDisconnectedTitle(String deviceName) {
    return '$deviceName Terputus';
  }

  @override
  String deviceDisconnectedBody(String deviceName) {
    return 'Silakan hubungkan kembali untuk terus menggunakan $deviceName Anda.';
  }

  @override
  String get onboardingSignIn => 'Masuk';

  @override
  String get onboardingYourName => 'Nama Anda';

  @override
  String get onboardingLanguage => 'Bahasa';

  @override
  String get onboardingPermissions => 'Izin';

  @override
  String get onboardingComplete => 'Selesai';

  @override
  String get onboardingWelcomeToOmi => 'Selamat datang di Omi';

  @override
  String get onboardingTellUsAboutYourself => 'Ceritakan tentang diri Anda';

  @override
  String get onboardingYoureAllSet => 'Anda siap';

  @override
  String get searchTranscriptOrSummary => 'Cari transkrip atau ringkasan';

  @override
  String get appNotAvailable => 'Aplikasi tidak tersedia';

  @override
  String get failedToConnectTodoist => 'Gagal terhubung ke Todoist';

  @override
  String get failedToConnectAsana => 'Gagal terhubung ke Asana';

  @override
  String get failedToConnectGoogleTasks => 'Gagal terhubung ke Google Tasks';

  @override
  String get failedToConnectClickUp => 'Gagal terhubung ke ClickUp';

  @override
  String failedToConnectServiceWithError(String serviceName, String error) {
    return 'Gagal terhubung ke $serviceName: $error';
  }

  @override
  String get successfullyConnectedTodoist => 'Berhasil terhubung ke Todoist';

  @override
  String get failedToConnectTodoistRetry => 'Gagal terhubung ke Todoist. Silakan coba lagi.';

  @override
  String get successfullyConnectedAsana => 'Berhasil terhubung ke Asana';

  @override
  String get failedToConnectAsanaRetry => 'Gagal terhubung ke Asana. Silakan coba lagi.';

  @override
  String get successfullyConnectedGoogleTasks => 'Berhasil terhubung ke Google Tasks';

  @override
  String get failedToConnectGoogleTasksRetry => 'Gagal terhubung ke Google Tasks. Silakan coba lagi.';

  @override
  String get successfullyConnectedClickUp => 'Berhasil terhubung ke ClickUp';

  @override
  String get failedToConnectClickUpRetry => 'Gagal terhubung ke ClickUp. Silakan coba lagi.';

  @override
  String get successfullyConnectedNotion => 'Berhasil terhubung ke Notion';

  @override
  String get failedToRefreshNotionStatus => 'Gagal memperbarui status Notion';

  @override
  String get successfullyConnectedGoogle => 'Berhasil terhubung ke Google';

  @override
  String get failedToRefreshGoogleStatus => 'Gagal memperbarui status Google';

  @override
  String get successfullyConnectedWhoop => 'Berhasil terhubung ke Whoop';

  @override
  String get failedToRefreshWhoopStatus => 'Gagal memperbarui status Whoop';

  @override
  String get successfullyConnectedGitHub => 'Berhasil terhubung ke GitHub';

  @override
  String get failedToRefreshGitHubStatus => 'Gagal memperbarui status GitHub';

  @override
  String get authFailedToSignInWithGoogle => 'Gagal masuk dengan Google. Silakan coba lagi.';

  @override
  String get authenticationFailed => 'Autentikasi gagal. Silakan coba lagi.';

  @override
  String get authFailedToSignInWithApple => 'Gagal masuk dengan Apple. Silakan coba lagi.';

  @override
  String get authAppleSignInFailedUseGoogle =>
      'Masuk dengan Apple tidak berhasil. Coba lagi atau lanjutkan dengan Google.';

  @override
  String get authFailedToRetrieveToken => 'Gagal mengambil token. Silakan coba lagi.';

  @override
  String get authUnexpectedErrorFirebase =>
      'Terjadi kesalahan tak terduga saat masuk dengan Firebase. Silakan coba lagi.';

  @override
  String get authUnexpectedError => 'Terjadi kesalahan tak terduga saat masuk. Silakan coba lagi.';

  @override
  String get accountSignInMethods => 'Metode masuk';

  @override
  String get accountAddSignInMethod => 'Tambahkan metode masuk';

  @override
  String get accountAddSignInMethodDetails =>
      'Tambahkan cara untuk masuk ke akun Omi ini. Paket, rekaman, dan integrasi Anda tetap tersimpan di akun ini.';

  @override
  String get accountSignInConflictTitle => 'Metode masuk ini tertaut ke akun lain';

  @override
  String get accountSignInConflictDetails =>
      'Anda masih masuk ke akun ini. Setiap akun Omi memiliki paket, rekaman, dan integrasinya sendiri.';

  @override
  String get accountSignInMethodAdded => 'Metode masuk ditambahkan';

  @override
  String get authFailedToLinkGoogle => 'Gagal menautkan akun Google. Silakan coba lagi.';

  @override
  String get authFailedToLinkApple => 'Gagal menautkan akun Apple. Silakan coba lagi.';

  @override
  String get onboardingBluetoothRequired => 'Bluetooth diperlukan untuk menghubungkan perangkat Omi Anda';

  @override
  String get onboardingBluetoothDeniedSystemPrefs => 'Izin Bluetooth ditolak. Harap aktifkan di Preferensi Sistem.';

  @override
  String onboardingBluetoothStatusCheckPrefs(String status) {
    return 'Status Bluetooth: $status. Harap periksa Preferensi Sistem.';
  }

  @override
  String onboardingFailedCheckBluetooth(String error) {
    return 'Gagal memeriksa status Bluetooth: $error';
  }

  @override
  String get onboardingNotificationDeniedSystemPrefs => 'Izin notifikasi ditolak. Harap aktifkan di Preferensi Sistem.';

  @override
  String get onboardingNotificationDeniedNotifications =>
      'Izin notifikasi ditolak. Harap aktifkan di pengaturan Notifikasi.';

  @override
  String onboardingNotificationStatusCheckPrefs(String status) {
    return 'Status notifikasi: $status. Harap periksa Preferensi Sistem.';
  }

  @override
  String onboardingFailedCheckNotification(String error) {
    return 'Gagal memeriksa status notifikasi: $error';
  }

  @override
  String get onboardingLocationGrantInSettings => 'Harap berikan izin lokasi di pengaturan untuk melanjutkan.';

  @override
  String get onboardingMicrophoneRequired => 'Mikrofon diperlukan untuk merekam audio';

  @override
  String get onboardingMicrophoneDenied => 'Izin mikrofon ditolak. Harap aktifkan di Preferensi Sistem.';

  @override
  String onboardingMicrophoneStatusCheckPrefs(String status) {
    return 'Status mikrofon: $status. Harap periksa Preferensi Sistem.';
  }

  @override
  String onboardingFailedCheckMicrophone(String error) {
    return 'Gagal memeriksa status mikrofon: $error';
  }

  @override
  String get onboardingScreenCaptureRequired => 'Perekaman layar diperlukan untuk merekam layar';

  @override
  String get onboardingScreenCaptureDenied => 'Izin perekaman layar ditolak. Harap aktifkan di Preferensi Sistem.';

  @override
  String onboardingScreenCaptureStatusCheckPrefs(String status) {
    return 'Status perekaman layar: $status. Harap periksa Preferensi Sistem.';
  }

  @override
  String onboardingFailedCheckScreenCapture(String error) {
    return 'Gagal memeriksa status perekaman layar: $error';
  }

  @override
  String get onboardingAccessibilityRequired => 'Aksesibilitas diperlukan untuk fitur lanjutan';

  @override
  String onboardingAccessibilityStatusCheckPrefs(String status) {
    return 'Status aksesibilitas: $status. Harap periksa Preferensi Sistem.';
  }

  @override
  String onboardingFailedCheckAccessibility(String error) {
    return 'Gagal memeriksa status aksesibilitas: $error';
  }

  @override
  String get msgCameraNotAvailable => 'Kamera tidak tersedia';

  @override
  String get msgCameraPermissionDenied => 'Izin kamera ditolak';

  @override
  String msgCameraAccessError(String error) {
    return 'Kesalahan akses kamera: $error';
  }

  @override
  String get msgPhotoError => 'Kesalahan mengambil foto';

  @override
  String get msgMaxImagesLimit => 'Maksimal 4 gambar dapat dipilih';

  @override
  String msgFilePickerError(String error) {
    return 'Kesalahan pemilih file: $error';
  }

  @override
  String msgSelectImagesError(String error) {
    return 'Kesalahan memilih gambar: $error';
  }

  @override
  String get msgPhotosPermissionDenied => 'Izin foto ditolak';

  @override
  String get msgSelectImagesGenericError => 'Kesalahan memilih gambar';

  @override
  String get msgMaxFilesLimit => 'Maksimal 4 file dapat dipilih';

  @override
  String msgSelectFilesError(String error) {
    return 'Kesalahan memilih file: $error';
  }

  @override
  String get msgSelectFilesGenericError => 'Kesalahan memilih file';

  @override
  String get msgUploadFileFailed => 'Gagal mengunggah file';

  @override
  String get msgReadingMemories => 'Membaca memori…';

  @override
  String get msgLearningMemories => 'Mempelajari memori…';

  @override
  String get msgUploadAttachedFileFailed => 'Gagal mengunggah file terlampir';

  @override
  String captureRecordingError(String error) {
    return 'Kesalahan perekaman: $error';
  }

  @override
  String captureRecordingStoppedDisplayIssue(String reason) {
    return 'Perekaman dihentikan: $reason. Anda mungkin perlu menghubungkan ulang layar eksternal atau memulai ulang perekaman.';
  }

  @override
  String get captureMicrophonePermissionRequired => 'Izin mikrofon diperlukan untuk merekam';

  @override
  String get captureMicrophonePermissionInSystemPreferences => 'Izin mikrofon dapat diatur di Preferensi Sistem';

  @override
  String get captureScreenRecordingPermissionRequired => 'Izin perekaman layar diperlukan';

  @override
  String get captureDisplayDetectionFailed => 'Deteksi tampilan gagal';

  @override
  String get devModeInvalidAudioBytesWebhookUrl => 'URL webhook audio bytes tidak valid';

  @override
  String get devModeInvalidRealtimeTranscriptWebhookUrl => 'URL webhook transkrip realtime tidak valid';

  @override
  String get devModeInvalidConversationCreatedWebhookUrl => 'URL webhook percakapan dibuat tidak valid';

  @override
  String get devModeInvalidDaySummaryWebhookUrl => 'URL webhook ringkasan harian tidak valid';

  @override
  String get devModeSettingsSaved => 'Pengaturan disimpan';

  @override
  String get voiceFailedToTranscribe => 'Gagal mentranskripsi audio';

  @override
  String get pdfTranscriptExport => 'Ekspor Transkrip';

  @override
  String get pdfConversationExport => 'Ekspor Percakapan';

  @override
  String pdfTitleLabel(String title) {
    return 'Judul: $title';
  }

  @override
  String get conversationNewIndicator => 'Baru';

  @override
  String conversationPhotosCount(int count) {
    return '$count foto';
  }

  @override
  String get mergingStatus => 'Menggabungkan…';

  @override
  String timeSecsSingular(int count) {
    return '$count detik';
  }

  @override
  String timeSecsPlural(int count) {
    return '$count detik';
  }

  @override
  String timeMinSingular(int count) {
    return '$count menit';
  }

  @override
  String timeMinsPlural(int count) {
    return '$count menit';
  }

  @override
  String timeMinsAndSecs(int mins, int secs) {
    return '$mins menit $secs detik';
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
    return '$hours jam $mins menit';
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
    return '${count}d';
  }

  @override
  String timeCompactMins(int count) {
    return '${count}m';
  }

  @override
  String timeCompactMinsAndSecs(int mins, int secs) {
    return '${mins}m ${secs}d';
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
  String get moveToFolder => 'Pindahkan ke Folder';

  @override
  String get noFoldersAvailable => 'Tidak ada folder tersedia';

  @override
  String get newFolder => 'Folder Baru';

  @override
  String get color => 'Warna';

  @override
  String get waitingForDevice => 'Menunggu perangkat…';

  @override
  String get saySomething => 'Katakan sesuatu…';

  @override
  String get initialisingSystemAudio => 'Menginisialisasi Audio Sistem';

  @override
  String get stopRecording => 'Hentikan Perekaman';

  @override
  String get continueRecording => 'Lanjutkan Perekaman';

  @override
  String get initialisingRecorder => 'Menginisialisasi Perekam';

  @override
  String get pauseRecording => 'Jeda Perekaman';

  @override
  String get resumeRecording => 'Lanjutkan Perekaman';

  @override
  String get noDailyRecapsYet => 'Belum ada ringkasan harian';

  @override
  String get dailyRecapsDescription => 'Ringkasan harian Anda akan muncul di sini setelah dibuat';

  @override
  String largeTimeGapDetected(String gap) {
    return 'Terdeteksi jeda waktu besar ($gap)';
  }

  @override
  String largeTimeGapsDetected(String gaps) {
    return 'Terdeteksi jeda waktu besar ($gaps)';
  }

  @override
  String get appleHealthNotAvailable => 'Apple Health tidak tersedia di perangkat ini';

  @override
  String get downloadAudio => 'Unduh Audio';

  @override
  String get audioDownloadSuccess => 'Audio berhasil diunduh';

  @override
  String get audioDownloadFailed => 'Gagal mengunduh audio';

  @override
  String get downloadingAudio => 'Mengunduh audio…';

  @override
  String get shareAudio => 'Bagikan Audio';

  @override
  String get preparingAudio => 'Menyiapkan Audio';

  @override
  String get gettingAudioFiles => 'Mendapatkan file audio…';

  @override
  String get downloadingAudioProgress => 'Mengunduh Audio';

  @override
  String get processingAudio => 'Memproses Audio';

  @override
  String get combiningAudioFiles => 'Menggabungkan file audio…';

  @override
  String get audioReady => 'Audio Siap';

  @override
  String get openingShareSheet => 'Membuka lembar berbagi…';

  @override
  String get audioShareFailed => 'Gagal Berbagi';

  @override
  String get dailyRecaps => 'Ringkasan Harian';

  @override
  String get removeFilter => 'Hapus Filter';

  @override
  String get categoryConversationAnalysis => 'Analisis Percakapan';

  @override
  String get categoryHealth => 'Kesehatan';

  @override
  String get categoryEducation => 'Pendidikan';

  @override
  String get categoryCommunication => 'Komunikasi';

  @override
  String get categoryEmotionalSupport => 'Dukungan Emosional';

  @override
  String get categoryProductivity => 'Produktivitas';

  @override
  String get categoryEntertainment => 'Hiburan';

  @override
  String get categoryFinancial => 'Keuangan';

  @override
  String get categoryTravel => 'Perjalanan';

  @override
  String get categorySafety => 'Keamanan';

  @override
  String get categoryShopping => 'Belanja';

  @override
  String get categorySocial => 'Sosial';

  @override
  String get categoryNews => 'Berita';

  @override
  String get categoryUtilities => 'Utilitas';

  @override
  String get categoryOther => 'Lainnya';

  @override
  String get capabilityChat => 'Obrolan';

  @override
  String get capabilityConversations => 'Percakapan';

  @override
  String get capabilityExternalIntegration => 'Integrasi Eksternal';

  @override
  String get capabilityNotification => 'Notifikasi';

  @override
  String get triggerAudioBytes => 'Byte Audio';

  @override
  String get triggerConversationCreation => 'Pembuatan Percakapan';

  @override
  String get triggerTranscriptProcessed => 'Transkrip Diproses';

  @override
  String get actionCreateConversations => 'Buat percakapan';

  @override
  String get actionCreateMemories => 'Buat kenangan';

  @override
  String get actionReadConversations => 'Baca percakapan';

  @override
  String get actionReadMemories => 'Baca kenangan';

  @override
  String get actionReadTasks => 'Baca tugas';

  @override
  String get scopeUserName => 'Nama Pengguna';

  @override
  String get scopeUserFacts => 'Fakta Pengguna';

  @override
  String get scopeUserConversations => 'Percakapan Pengguna';

  @override
  String get scopeUserChat => 'Obrolan Pengguna';

  @override
  String get capabilitySummary => 'Ringkasan';

  @override
  String get capabilityFeatured => 'Unggulan';

  @override
  String get capabilityTasks => 'Tugas';

  @override
  String get capabilityIntegrations => 'Integrasi';

  @override
  String get categoryProductivityLifestyle => 'Produktivitas & Gaya Hidup';

  @override
  String get categorySocialEntertainment => 'Sosial & Hiburan';

  @override
  String get categoryProductivityTools => 'Alat Produktivitas';

  @override
  String get categoryPersonalWellness => 'Kesejahteraan Pribadi';

  @override
  String get rating => 'Peringkat';

  @override
  String get categories => 'Kategori';

  @override
  String get sortBy => 'Urutkan';

  @override
  String get highestRating => 'Peringkat tertinggi';

  @override
  String get lowestRating => 'Peringkat terendah';

  @override
  String get resetFilters => 'Reset filter';

  @override
  String get applyFilters => 'Terapkan filter';

  @override
  String get mostInstalls => 'Paling banyak diinstal';

  @override
  String get couldNotOpenUrl => 'Tidak dapat membuka URL. Silakan coba lagi.';

  @override
  String get newTask => 'Tugas baru';

  @override
  String get viewAll => 'Lihat semua';

  @override
  String get expand => 'Perluas';

  @override
  String get addTask => 'Tambah tugas';

  @override
  String get addMcpServer => 'Tambah server MCP';

  @override
  String get connectExternalAiTools => 'Hubungkan alat AI eksternal';

  @override
  String get mcpServerUrl => 'MCP Server URL';

  @override
  String mcpServerConnected(int count) {
    return '$count alat berhasil terhubung';
  }

  @override
  String get mcpSignInNeeded => 'Koneksi ini memerlukan login baru.';

  @override
  String get mcpConnectionFailed => 'Gagal terhubung ke server MCP';

  @override
  String get authorizingMcpServer => 'Mengotorisasi…';

  @override
  String get whereDidYouHearAboutOmi => 'Bagaimana kamu menemukan kami?';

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
  String get friendWordOfMouth => 'Teman';

  @override
  String get otherSource => 'Lainnya';

  @override
  String get pleaseSpecify => 'Mohon sebutkan';

  @override
  String get event => 'Acara';

  @override
  String get coworker => 'Rekan kerja';

  @override
  String get linkedIn => 'LinkedIn';

  @override
  String get appStore => 'App Store';

  @override
  String get googleSearch => 'Google Search';

  @override
  String get audioPlaybackUnavailable => 'File audio tidak tersedia untuk diputar';

  @override
  String get audioPlaybackFailed => 'Tidak dapat memutar audio. File mungkin rusak atau hilang.';

  @override
  String get connectionGuide => 'Panduan Koneksi';

  @override
  String get iveDoneThis => 'Saya sudah melakukannya';

  @override
  String get pairNewDevice => 'Pasangkan perangkat baru';

  @override
  String get dontSeeYourDevice => 'Tidak melihat perangkat Anda?';

  @override
  String get reportAnIssue => 'Laporkan masalah';

  @override
  String get pairingTitleOmi => 'Nyalakan Omi';

  @override
  String get pairingDescOmi =>
      'Tekan dan tahan tombol sampai Omi bergetar. Lampu merah berarti perangkat menyala dan siap dipasangkan.';

  @override
  String get pairingTitleOmiDevkit => 'Masukkan Omi DevKit ke Mode Pemasangan';

  @override
  String get pairingDescOmiDevkit =>
      'Tekan tombol sekali untuk menyalakan. LED akan berkedip ungu saat dalam mode pemasangan.';

  @override
  String get pairingTitleOmiGlass => 'Nyalakan Omi Glass';

  @override
  String get pairingDescOmiGlass => 'Tekan dan tahan tombol samping selama 3 detik untuk menyalakan.';

  @override
  String get pairingTitlePlaudNote => 'Masukkan Plaud Note ke Mode Pemasangan';

  @override
  String get pairingDescPlaudNote =>
      'Tekan dan tahan tombol samping selama 2 detik. LED merah akan berkedip saat siap dipasangkan.';

  @override
  String get pairingTitleBee => 'Masukkan Bee ke Mode Pemasangan';

  @override
  String get pairingDescBee => 'Tekan tombol 5 kali berturut-turut. Lampu akan mulai berkedip biru dan hijau.';

  @override
  String get pairingTitleLimitless => 'Masukkan Limitless ke Mode Pemasangan';

  @override
  String get pairingDescLimitless =>
      'Saat lampu menyala, tekan sekali lalu tekan dan tahan hingga perangkat menunjukkan lampu merah muda, lalu lepaskan.';

  @override
  String get pairingTitleFriendPendant => 'Masukkan Friend Pendant ke Mode Pemasangan';

  @override
  String get pairingDescFriendPendant =>
      'Tekan tombol pada liontin untuk menyalakannya. Perangkat akan masuk mode pemasangan secara otomatis.';

  @override
  String get pairingTitleFieldy => 'Masukkan Fieldy ke Mode Pemasangan';

  @override
  String get pairingDescFieldy => 'Tekan dan tahan perangkat hingga lampu muncul untuk menyalakannya.';

  @override
  String get pairingTitleAppleWatch => 'Hubungkan Apple Watch';

  @override
  String get pairingDescAppleWatch =>
      'Instal dan buka aplikasi Omi di Apple Watch Anda, lalu ketuk Hubungkan di aplikasi.';

  @override
  String get pairingTitleNeoOne => 'Masukkan Neo One ke Mode Pemasangan';

  @override
  String get pairingDescNeoOne => 'Tekan dan tahan tombol daya hingga LED berkedip. Perangkat akan dapat ditemukan.';

  @override
  String get downloadingFromDevice => 'Mengunduh dari perangkat';

  @override
  String get reconnectingToInternet => 'Menyambung kembali ke internet…';

  @override
  String uploadingToCloud(int current, int total) {
    return 'Mengunggah $current dari $total';
  }

  @override
  String get processingOnServer => 'Memproses di server…';

  @override
  String processingOnServerProgress(int current, int total) {
    return 'Memproses… $current/$total segmen';
  }

  @override
  String get processedStatus => 'Diproses';

  @override
  String get corruptedStatus => 'Rusak';

  @override
  String nPending(int count) {
    return '$count tertunda';
  }

  @override
  String nProcessed(int count) {
    return '$count diproses';
  }

  @override
  String get synced => 'Tersinkronisasi';

  @override
  String get noPendingRecordings => 'Tidak ada rekaman tertunda';

  @override
  String get noProcessedRecordings => 'Belum ada rekaman yang diproses';

  @override
  String get pending => 'Tertunda';

  @override
  String whatsNewInVersion(String version) {
    return 'Yang Baru di $version';
  }

  @override
  String get addToYourTaskList => 'Tambahkan ke daftar tugas Anda?';

  @override
  String get failedToCreateShareLink => 'Gagal membuat tautan berbagi';

  @override
  String get deleteGoal => 'Hapus Tujuan';

  @override
  String get deviceUpToDate => 'Perangkat Anda sudah diperbarui';

  @override
  String get wifiConfiguration => 'Konfigurasi WiFi';

  @override
  String get wifiConfigurationSubtitle => 'Masukkan kredensial WiFi Anda agar perangkat dapat mengunduh firmware.';

  @override
  String get networkNameSsid => 'Nama Jaringan (SSID)';

  @override
  String get enterWifiNetworkName => 'Masukkan nama jaringan WiFi';

  @override
  String get enterWifiPassword => 'Masukkan kata sandi WiFi';

  @override
  String get appIconLabel => 'App Icon';

  @override
  String get onboardingWhatIKnowAboutYouTitle => 'Inilah yang saya ketahui tentang Anda';

  @override
  String get onboardingWhatIKnowAboutYouDescription => 'Peta ini diperbarui saat Omi belajar dari percakapan Anda.';

  @override
  String get apiEnvironment => 'Lingkungan API';

  @override
  String get production => 'Produksi';

  @override
  String get staging => 'Pengujian';

  @override
  String get switchRequiresRestart => 'Pergantian memerlukan restart aplikasi';

  @override
  String get switchApiConfirmTitle => 'Ganti Lingkungan API';

  @override
  String switchApiConfirmBody(String environment) {
    return 'Beralih ke $environment? Anda perlu menutup dan membuka kembali aplikasi agar perubahan diterapkan.';
  }

  @override
  String get switchAndRestart => 'Ganti';

  @override
  String get stagingDisclaimer =>
      'Lingkungan pengujian mungkin tidak stabil, memiliki kinerja yang tidak konsisten, dan data mungkin hilang. Hanya untuk pengujian.';

  @override
  String get apiEnvSavedRestartRequired => 'Tersimpan. Tutup dan buka kembali aplikasi untuk menerapkan perubahan.';

  @override
  String get shared => 'Dibagikan';

  @override
  String get onlyYouCanSeeConversation => 'Hanya Anda yang dapat melihat percakapan ini';

  @override
  String get anyoneWithLinkCanView => 'Siapa pun yang memiliki tautan dapat melihat';

  @override
  String get tasksCleanTodayTitle => 'Bersihkan tugas hari ini?';

  @override
  String get tasksCleanTodayMessage => 'Ini hanya akan menghapus tenggat waktu';

  @override
  String get tasksOverdue => 'Terlambat';

  @override
  String get phoneCallsWithOmi => 'Panggilan dengan Omi';

  @override
  String get phoneCallsSubtitle => 'Telepon dengan transkripsi real-time';

  @override
  String get phoneSetupStep1Title => 'Verifikasi nomor telepon Anda';

  @override
  String get phoneSetupStep1Subtitle => 'Kami akan menelepon untuk mengonfirmasi';

  @override
  String get phoneSetupStep2Title => 'Masukkan kode verifikasi';

  @override
  String get phoneSetupStep2Subtitle => 'Kode pendek yang Anda ketik saat panggilan';

  @override
  String get phoneSetupStep3Title => 'Mulai menelepon kontak Anda';

  @override
  String get phoneSetupStep3Subtitle => 'Dengan transkripsi langsung bawaan';

  @override
  String get phoneGetStarted => 'Mulai';

  @override
  String get callRecordingConsentDisclaimer => 'Rekaman panggilan mungkin memerlukan persetujuan di yurisdiksi Anda';

  @override
  String get enterYourNumber => 'Masukkan nomor Anda';

  @override
  String get phoneNumberCallerIdHint => 'Setelah diverifikasi, ini menjadi ID penelepon Anda';

  @override
  String get phoneNumberHint => 'Nomor telepon';

  @override
  String get failedToStartVerification => 'Gagal memulai verifikasi';

  @override
  String get phoneContinue => 'Lanjutkan';

  @override
  String get verifyYourNumber => 'Verifikasi nomor Anda';

  @override
  String get answerTheCallFrom => 'Jawab panggilan dari';

  @override
  String get onTheCallEnterThisCode => 'Saat panggilan, masukkan kode ini';

  @override
  String get followTheVoiceInstructions => 'Ikuti petunjuk suara';

  @override
  String get statusCalling => 'Memanggil…';

  @override
  String get statusCallInProgress => 'Panggilan berlangsung';

  @override
  String get statusVerifiedLabel => 'Terverifikasi';

  @override
  String get statusCallMissed => 'Panggilan tak terjawab';

  @override
  String get statusTimedOut => 'Waktu habis';

  @override
  String get phoneTryAgain => 'Coba lagi';

  @override
  String get phonePageTitle => 'Telepon';

  @override
  String get phoneContactsTab => 'Kontak';

  @override
  String get phoneKeypadTab => 'Keypad';

  @override
  String get grantContactsAccess => 'Berikan akses ke kontak Anda';

  @override
  String get phoneAllow => 'Izinkan';

  @override
  String get phoneSearchHint => 'Cari';

  @override
  String get phoneNoContactsFound => 'Tidak ada kontak ditemukan';

  @override
  String get phoneEnterNumber => 'Masukkan nomor';

  @override
  String get failedToStartCall => 'Gagal memulai panggilan';

  @override
  String get callStateConnecting => 'Menghubungkan…';

  @override
  String get callStateRinging => 'Berdering…';

  @override
  String get callStateEnded => 'Panggilan berakhir';

  @override
  String get callStateFailed => 'Panggilan gagal';

  @override
  String get transcriptPlaceholder => 'Transkripsi akan muncul di sini…';

  @override
  String get phoneUnmute => 'Bunyikan';

  @override
  String get phoneMute => 'Bisukan';

  @override
  String get phoneSpeaker => 'Speaker';

  @override
  String get phoneEndCall => 'Akhiri';

  @override
  String get phoneCallSettingsTitle => 'Pengaturan panggilan';

  @override
  String get showPhoneCallButtonTitle => 'Tampilkan Tombol Panggilan';

  @override
  String get showPhoneCallButtonDesc => 'Tampilkan tombol panggilan telepon di layar utama';

  @override
  String get yourVerifiedNumbers => 'Nomor terverifikasi Anda';

  @override
  String get verifiedNumbersDescription => 'Saat Anda menelepon seseorang, mereka akan melihat nomor ini';

  @override
  String get noVerifiedNumbers => 'Tidak ada nomor terverifikasi';

  @override
  String deletePhoneNumberConfirm(String phoneNumber) {
    return 'Hapus $phoneNumber?';
  }

  @override
  String get deletePhoneNumberWarning => 'Anda perlu memverifikasi lagi untuk menelepon';

  @override
  String get phoneDeleteButton => 'Hapus';

  @override
  String verifiedMinutesAgo(int minutes) {
    return 'Diverifikasi ${minutes}m lalu';
  }

  @override
  String verifiedHoursAgo(int hours) {
    return 'Diverifikasi ${hours}j lalu';
  }

  @override
  String verifiedDaysAgo(int days) {
    return 'Diverifikasi ${days}h lalu';
  }

  @override
  String verifiedOnDate(String date) {
    return 'Diverifikasi pada $date';
  }

  @override
  String get verifiedFallback => 'Terverifikasi';

  @override
  String get callAlreadyInProgress => 'Panggilan sedang berlangsung';

  @override
  String get failedToGetCallToken => 'Gagal mendapatkan token. Verifikasi nomor Anda terlebih dahulu.';

  @override
  String get failedToInitializeCallService => 'Gagal menginisialisasi layanan panggilan';

  @override
  String get speakerLabelYou => 'Anda';

  @override
  String get speakerLabelUnknown => 'Tidak dikenal';

  @override
  String get showDailyScoreOnHomepage => 'Tampilkan Skor Harian di beranda';

  @override
  String get showTasksOnHomepage => 'Tampilkan Tugas di beranda';

  @override
  String get phoneCallsUnlimitedOnly => 'Panggilan Telepon via Omi';

  @override
  String get phoneCallsUpsellSubtitle =>
      'Lakukan panggilan melalui Omi dan dapatkan transkripsi real-time, ringkasan otomatis, dan lainnya.';

  @override
  String get phoneCallsUpsellFeature1 => 'Transkripsi real-time setiap panggilan';

  @override
  String get phoneCallsUpsellFeature2 => 'Ringkasan panggilan otomatis dan tugas';

  @override
  String get phoneCallsUpsellFeature3 => 'Penerima melihat nomor asli Anda, bukan nomor acak';

  @override
  String get phoneCallsUpgradeButton => 'Upgrade ke Unlimited';

  @override
  String get phoneCallsMaybeLater => 'Mungkin nanti';

  @override
  String get deleteSynced => 'Hapus yang disinkronkan';

  @override
  String get deletePending => 'Hapus yang tertunda';

  @override
  String get deleteAll => 'Hapus semua';

  @override
  String nFiles(int count) {
    return '$count rekaman';
  }

  @override
  String get manageStorage => 'Kelola penyimpanan';

  @override
  String get phoneKeypad => 'Keypad';

  @override
  String get phoneHideKeypad => 'Sembunyikan keypad';

  @override
  String get fairUsePolicy => 'Penggunaan Wajar';

  @override
  String get fairUseLoadError => 'Tidak dapat memuat status penggunaan wajar. Silakan coba lagi.';

  @override
  String get fairUseStatusNormal => 'Penggunaan Anda dalam batas normal.';

  @override
  String get fairUseStageNormal => 'Normal';

  @override
  String get fairUseStageWarning => 'Peringatan';

  @override
  String get fairUseStageThrottle => 'Dibatasi';

  @override
  String get fairUseStageRestrict => 'Diblokir';

  @override
  String get fairUseSpeechUsage => 'Penggunaan Ucapan';

  @override
  String get fairUseToday => 'Hari ini';

  @override
  String get fairUse3Day => '3 hari bergulir';

  @override
  String get fairUseWeekly => 'Mingguan bergulir';

  @override
  String get fairUseAboutTitle => 'Tentang Penggunaan Wajar';

  @override
  String get fairUseAboutBody =>
      'Omi dirancang untuk percakapan pribadi, rapat, dan interaksi langsung. Penggunaan diukur dari waktu berbicara, bukan waktu terhubung. Jika penggunaanmu jauh di atas penggunaan pribadi normal, kamu akan mendapat peringatan lebih dulu. Penggunaan berat yang terus-menerus dapat memperlambat atau membatasi transkripsi.';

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
  String get transcriptionPaused => 'Merekam, menghubungkan ulang';

  @override
  String get transcriptionPausedReconnecting => 'Masih merekam — menghubungkan ulang ke transkripsi…';

  @override
  String fairUseBannerStatus(String status) {
    return 'Penggunaan Wajar: $status';
  }

  @override
  String get improveConnectionTitle => 'Tingkatkan Koneksi';

  @override
  String get improveConnectionContent =>
      'Kami telah meningkatkan cara Omi tetap terhubung ke perangkat Anda. Untuk mengaktifkan ini, buka halaman Info Perangkat, ketuk \"Putuskan Perangkat\", lalu pasangkan perangkat Anda kembali.';

  @override
  String get improveConnectionAction => 'Mengerti';

  @override
  String clockSkewWarning(int minutes) {
    return 'Jam perangkat Anda melenceng ~$minutes menit. Periksa pengaturan tanggal & waktu.';
  }

  @override
  String get omisStorage => 'Penyimpanan Omi';

  @override
  String get phoneStorage => 'Penyimpanan Telepon';

  @override
  String get cloudStorage => 'Penyimpanan Cloud';

  @override
  String get howSyncingWorks => 'Cara kerja sinkronisasi';

  @override
  String get noSyncedRecordings => 'Belum ada rekaman yang disinkronkan';

  @override
  String get recordingsSyncAutomatically => 'Rekaman disinkronkan secara otomatis — tidak perlu tindakan.';

  @override
  String get filesDownloadedUploadedNextTime => 'File yang sudah diunduh akan diunggah lain kali.';

  @override
  String nConversationsCreated(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count percakapan dibuat',
      one: '1 percakapan dibuat',
    );
    return '$_temp0';
  }

  @override
  String get tapToView => 'Ketuk untuk melihat';

  @override
  String get syncFailed => 'Sinkronisasi gagal';

  @override
  String get keepSyncing => 'Lanjutkan sinkronisasi';

  @override
  String get cancelSyncQuestion => 'Batalkan sinkronisasi?';

  @override
  String get phoneStorageDesc =>
      'Saat Omi terhubung kembali, rekaman ditransfer otomatis ke ponsel Anda sebelum diunggah.';

  @override
  String get cloudStorageDesc =>
      'Setelah diunggah, rekaman Anda diproses dan ditranskripsikan. Percakapan akan tersedia dalam satu menit.';

  @override
  String get tipKeepPhoneNearby => 'Jaga ponsel Anda dekat untuk sinkronisasi lebih cepat';

  @override
  String get tipStableInternet => 'Internet stabil mempercepat unggahan cloud';

  @override
  String get tipAutoSync => 'Rekaman disinkronkan secara otomatis';

  @override
  String get storageSection => 'Penyimpanan';

  @override
  String get permissions => 'Izin';

  @override
  String get permissionEnabled => 'Diaktifkan';

  @override
  String get permissionEnable => 'Aktifkan';

  @override
  String get permissionsPageDescription =>
      'Omi menggunakan izin ini untuk terhubung ke perangkatmu, merekam audio, tetap bekerja di latar belakang, mengirim pengingat, dan mencatat lokasi terjadinya percakapan.';

  @override
  String get permissionsRequiredDescription =>
      'Omi memerlukan beberapa izin agar dapat berfungsi dengan baik. Silakan berikan izin untuk melanjutkan.';

  @override
  String get permissionsSetupTitle => 'Dapatkan pengalaman terbaik';

  @override
  String get permissionsChangeAnytime => 'Anda dapat mengubahnya kapan saja di Pengaturan > Izin';

  @override
  String get location => 'Lokasi';

  @override
  String get microphone => 'Mikrofon';

  @override
  String get whyAreYouCanceling => 'Mengapa Anda membatalkan?';

  @override
  String get cancelReasonSubtitle => 'Bisakah Anda memberi tahu kami mengapa Anda pergi?';

  @override
  String get cancelReasonTooExpensive => 'Terlalu mahal';

  @override
  String get cancelReasonNotUsing => 'Tidak cukup menggunakannya';

  @override
  String get cancelReasonMissingFeatures => 'Fitur yang hilang';

  @override
  String get cancelReasonAudioQuality => 'Kualitas audio/transkripsi';

  @override
  String get cancelReasonBatteryDrain => 'Kekhawatiran pengurasan baterai';

  @override
  String get cancelReasonFoundAlternative => 'Menemukan alternatif';

  @override
  String get cancelReasonOther => 'Lainnya';

  @override
  String get tellUsMore => 'Ceritakan lebih lanjut (opsional)';

  @override
  String get cancelReasonDetailHint => 'Kami menghargai umpan balik apa pun…';

  @override
  String get justAMoment => 'Sebentar, silakan';

  @override
  String get cancelConsequencesSubtitle =>
      'Kami sangat menyarankan untuk menjelajahi opsi lain Anda daripada membatalkan.';

  @override
  String cancelBillingPeriodInfo(String date) {
    return 'Paket Anda akan tetap aktif hingga $date. Setelah itu, Anda akan dipindahkan ke versi gratis dengan fitur terbatas.';
  }

  @override
  String cancelTrialNotice(String date) {
    return 'Uji coba gratis Anda berlaku hingga $date. Anda tidak membayar apa pun sebelum itu.';
  }

  @override
  String get keepMyTrial => 'Pertahankan Uji Coba';

  @override
  String get ifYouCancel => 'Jika Anda membatalkan:';

  @override
  String get cancelConsequenceNoAccess => 'Transkripsi cloud dibatasi pada jam bulanan paket gratis.';

  @override
  String get cancelConsequenceBattery =>
      'Setelah jam cloud gratis habis, Anda bisa mentranskripsi di ponsel yang didukung.';

  @override
  String get cancelConsequenceSpeakers => 'Tidak dapat mengenali orang lain dari suaranya.';

  @override
  String get confirmAndCancel => 'Konfirmasi dan batalkan';

  @override
  String get cancelConsequencePhoneCalls => 'Tidak ada transkripsi panggilan telepon real-time';

  @override
  String get feedbackTitleTooExpensive => 'Harga berapa yang cocok untuk Anda?';

  @override
  String get feedbackTitleMissingFeatures => 'Fitur apa yang Anda butuhkan?';

  @override
  String get feedbackTitleAudioQuality => 'Masalah apa yang Anda alami?';

  @override
  String get feedbackTitleBatteryDrain => 'Ceritakan tentang masalah baterai';

  @override
  String get feedbackTitleFoundAlternative => 'Anda beralih ke apa?';

  @override
  String get feedbackTitleNotUsing => 'Apa yang membuat Anda menggunakan Omi lebih banyak?';

  @override
  String get feedbackSubtitleTooExpensive => 'Umpan balik Anda membantu kami menemukan keseimbangan yang tepat.';

  @override
  String get feedbackSubtitleMissingFeatures => 'Kami selalu membangun — ini membantu kami memprioritaskan.';

  @override
  String get feedbackSubtitleAudioQuality => 'Kami ingin memahami apa yang salah.';

  @override
  String get feedbackSubtitleBatteryDrain => 'Ini membantu tim perangkat keras kami meningkatkan.';

  @override
  String get feedbackSubtitleFoundAlternative => 'Kami ingin tahu apa yang menarik perhatian Anda.';

  @override
  String get feedbackSubtitleNotUsing => 'Kami ingin membuat Omi lebih berguna untuk Anda.';

  @override
  String get deviceDiagnostics => 'Diagnostik Perangkat';

  @override
  String get signalStrength => 'Kekuatan Sinyal';

  @override
  String get connectionUptime => 'Waktu Aktif';

  @override
  String get reconnections => 'Koneksi Ulang';

  @override
  String get disconnectHistory => 'Riwayat Pemutusan';

  @override
  String get noDisconnectsRecorded => 'Tidak ada pemutusan yang tercatat';

  @override
  String get diagnostics => 'Diagnostik';

  @override
  String get waitingForData => 'Menunggu data…';

  @override
  String get liveRssiOverTime => 'RSSI langsung seiring waktu';

  @override
  String get noRssiDataYet => 'Belum ada data RSSI';

  @override
  String get collectingData => 'Mengumpulkan data…';

  @override
  String get cleanDisconnect => 'Pemutusan bersih';

  @override
  String get connectionTimeout => 'Waktu koneksi habis';

  @override
  String get remoteDeviceTerminated => 'Perangkat jarak jauh memutuskan koneksi';

  @override
  String get pairedToAnotherPhone => 'Dipasangkan dengan ponsel lain';

  @override
  String get linkKeyMismatch => 'Ketidakcocokan kunci tautan';

  @override
  String get connectionFailed => 'Koneksi gagal';

  @override
  String get appClosed => 'Aplikasi ditutup';

  @override
  String get manualDisconnect => 'Pemutusan manual';

  @override
  String lastNEvents(int count) {
    return '$count peristiwa terakhir';
  }

  @override
  String get signal => 'Sinyal';

  @override
  String get battery => 'Baterai';

  @override
  String get excellent => 'Sangat Baik';

  @override
  String get good => 'Baik';

  @override
  String get fair => 'Cukup';

  @override
  String get weak => 'Lemah';

  @override
  String gattError(String code) {
    return 'Kesalahan GATT ($code)';
  }

  @override
  String get batteryHistory => 'Baterai';

  @override
  String get noBatteryDataYet => 'Belum ada data baterai';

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
    return 'Ini akan mengganti firmware Anda saat ini dengan versi stabil terbaru ($version). Perangkat Anda akan dimulai ulang setelah pembaruan.';
  }

  @override
  String get stableFirmware => 'Firmware Stabil';

  @override
  String get fetchingStableFirmware => 'Mengambil firmware stabil terbaru…';

  @override
  String get noStableFirmwareFound => 'Tidak dapat menemukan versi firmware stabil untuk perangkat Anda.';

  @override
  String get installStableFirmware => 'Pasang firmware stabil';

  @override
  String get alreadyOnStableFirmware => 'Anda sudah menggunakan versi stabil terbaru.';

  @override
  String audioSavedLocally(String duration) {
    return '$duration audio disimpan secara lokal';
  }

  @override
  String uploadingAudioForTranscription(String duration) {
    return 'Mengunggah $duration audio untuk transkripsi…';
  }

  @override
  String audioUploadRetrying(String duration) {
    return 'Mencoba mengunggah lagi… $duration audio tetap tersimpan di ponsel Anda';
  }

  @override
  String audioUploadFailedTapRetry(String duration) {
    return 'Unggahan gagal — $duration audio tetap tersimpan di ponsel Anda. Ketuk untuk mencoba lagi.';
  }

  @override
  String audioUploadFailedKeptLocal(String duration) {
    return 'Unggahan gagal — $duration audio tetap tersimpan di ponsel Anda.';
  }

  @override
  String get listeningTranscriptWillAppear => 'Mendengarkan… transkrip akan muncul di sini.';

  @override
  String get recordingOfflineTranscriptWillCatchUp =>
      'Merekam offline — transkrip akan menyusul saat Anda kembali online.';

  @override
  String get transcriptionUnavailableRecordingSaved =>
      'Transkripsi tidak tersedia — perekaman berlanjut dan audio Anda tersimpan.';

  @override
  String get captureNoAudioFromPendant => 'Tidak ada audio dari liontin';

  @override
  String get capturing => 'Merekam';

  @override
  String get capturingPhotos => 'Mengambil foto';

  @override
  String get willSyncAutomatically => 'akan disinkronkan secara otomatis';

  @override
  String get enableLocationTitle => 'Aktifkan Lokasi';

  @override
  String get enableLocationDescription => 'Izin lokasi diperlukan untuk menemukan perangkat Bluetooth di dekatnya.';

  @override
  String get voiceRecordingFound => 'Rekaman ditemukan';

  @override
  String get transcriptionConnecting => 'Menghubungkan transkripsi…';

  @override
  String get transcriptionReconnecting => 'Menghubungkan ulang transkripsi…';

  @override
  String get transcriptionUnavailable => 'Transkripsi tidak tersedia';

  @override
  String get audioOutput => 'Output audio';

  @override
  String get firmwareWarningTitle => 'Penting: Baca Sebelum Memperbarui';

  @override
  String get firmwareFormatWarning =>
      'Firmware ini akan memformat kartu SD. Pastikan semua data offline telah disinkronkan sebelum memperbarui.\n\nJika Anda melihat lampu merah berkedip setelah menginstal versi ini, jangan khawatir. Cukup hubungkan perangkat ke aplikasi dan lampu akan berubah menjadi biru. Lampu merah berarti jam perangkat belum disinkronkan.';

  @override
  String get continueAnyway => 'Lanjutkan';

  @override
  String get tasksClearCompleted => 'Hapus yang selesai';

  @override
  String get tasksSelectAll => 'Pilih semua';

  @override
  String tasksDeleteSelected(int count) {
    return 'Hapus $count tugas';
  }

  @override
  String get tasksMarkComplete => 'Ditandai selesai';

  @override
  String get appleHealthManageNote =>
      'Omi mengakses Apple Health melalui framework HealthKit dari Apple. Anda dapat mencabut akses kapan saja di Pengaturan iOS.';

  @override
  String get appleHealthConnectCta => 'Hubungkan ke Apple Health';

  @override
  String get appleHealthDisconnectCta => 'Putuskan Apple Health';

  @override
  String get appleHealthConnectedBadge => 'Terhubung';

  @override
  String get appleHealthFeatureChatTitle => 'Bicarakan kesehatan Anda';

  @override
  String get appleHealthFeatureChatDesc => 'Tanyakan pada Omi tentang langkah, tidur, detak jantung, dan latihan Anda.';

  @override
  String get appleHealthFeatureReadOnlyTitle => 'Akses hanya-baca';

  @override
  String get appleHealthFeatureReadOnlyDesc => 'Omi tidak pernah menulis ke Apple Health atau mengubah data Anda.';

  @override
  String get appleHealthFeatureSecureTitle => 'Sinkronisasi aman';

  @override
  String get appleHealthFeatureSecureDesc => 'Data Apple Health Anda disinkronkan secara pribadi ke akun Omi.';

  @override
  String get appleHealthDeniedTitle => 'Akses Apple Health ditolak';

  @override
  String get appleHealthDeniedBody =>
      'Omi tidak memiliki izin untuk membaca data Apple Health Anda. Aktifkan di Pengaturan iOS → Privasi & Keamanan → Health → Omi.';

  @override
  String get deleteFlowReasonTitle => 'Mengapa Anda pergi?';

  @override
  String get deleteFlowReasonSubtitle => 'Masukan Anda membantu kami meningkatkan Omi untuk semua orang.';

  @override
  String get deleteReasonPrivacy => 'Kekhawatiran privasi';

  @override
  String get deleteReasonNotUsing => 'Tidak cukup sering menggunakannya';

  @override
  String get deleteReasonMissingFeatures => 'Fitur yang saya butuhkan tidak ada';

  @override
  String get deleteReasonTechnicalIssues => 'Terlalu banyak masalah teknis';

  @override
  String get deleteReasonFoundAlternative => 'Menggunakan sesuatu yang lain';

  @override
  String get deleteReasonTakingBreak => 'Hanya sedang istirahat';

  @override
  String get deleteReasonOther => 'Lainnya';

  @override
  String get deletePauseInsteadTitle => 'Jeda Omi saja?';

  @override
  String get deletePauseInsteadSubtitle => 'Hentikan perekaman dan simpan semuanya. Kembali kapan saja.';

  @override
  String get deletePauseRecordingLine => 'Perekaman akan berhenti. Tidak ada rekaman baru saat Anda pergi.';

  @override
  String get deletePauseKeepLine => 'Kenangan, percakapan, dan aplikasi Anda tetap seperti semula.';

  @override
  String get deletePauseReturnLine =>
      'Anda tetap masuk. Lanjutkan perekaman kapan saja. Langganan Anda tetap berjalan seperti biasa.';

  @override
  String get pauseOmiButton => 'Jeda Omi';

  @override
  String get continueDeletingButton => 'Lanjutkan Penghapusan';

  @override
  String get deleteFlowFeedbackTitle => 'Beri tahu kami lebih banyak';

  @override
  String get deleteFlowFeedbackSubtitle => 'Apa yang akan membuat Omi cocok untuk Anda?';

  @override
  String get deleteFlowFeedbackHint => 'Opsional — pendapat Anda membantu kami membuat produk yang lebih baik.';

  @override
  String get deleteFlowConfirmTitle => 'Hapus akun Anda?';

  @override
  String get deleteFlowConfirmSubtitle => 'Ini tidak dapat dibatalkan, bahkan oleh tim dukungan.';

  @override
  String get deleteConsequenceSubscription => 'Langganan aktif apa pun akan dibatalkan.';

  @override
  String get deleteConsequenceNoRecovery => 'Akun Anda tidak dapat dipulihkan — bahkan oleh tim dukungan.';

  @override
  String deletePendingRecordingsWarning(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count rekaman masih diproses. Jika dihapus sekarang, rekaman ini akan hilang.',
      one: '1 rekaman masih diproses. Jika dihapus sekarang, rekaman ini akan hilang.',
    );
    return '$_temp0';
  }

  @override
  String deleteGracePeriodNotice(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'Masuk lagi dalam $days hari untuk memulihkan akun Anda.',
      one: 'Masuk lagi dalam 1 hari untuk memulihkan akun Anda.',
    );
    return '$_temp0';
  }

  @override
  String get deleteTypeToConfirm => 'Ketik DELETE untuk konfirmasi';

  @override
  String get deleteConfirmationWord => 'DELETE';

  @override
  String get deleteAccountPermanently => 'Hapus akun secara permanen';

  @override
  String get keepMyAccount => 'Pertahankan akun saya';

  @override
  String get deleteAccountFailed => 'Tidak dapat menghapus akun Anda. Silakan coba lagi.';

  @override
  String get planUpdate => 'Pembaruan Paket';

  @override
  String get upgradeYourPlan => 'Tingkatkan Paket Anda';

  @override
  String get youAreOnAPaidPlan => 'Anda menggunakan paket berbayar.';

  @override
  String get chatTitle => 'Obrolan';

  @override
  String get chatMessages => 'pesan';

  @override
  String get unlimitedChatThisMonth => 'Pesan obrolan tak terbatas bulan ini';

  @override
  String chatUsedOfLimitCompute(String used, String limit) {
    return '$used dari $limit anggaran komputasi terpakai';
  }

  @override
  String chatUsedOfLimitMessages(String used, String limit) {
    return '$used dari $limit pesan terpakai bulan ini';
  }

  @override
  String chatUsageProgress(String used, String limit) {
    return '$used / $limit terpakai';
  }

  @override
  String get chatLimitReachedUpgrade => 'Batas obrolan tercapai. Upgrade untuk lebih banyak pesan.';

  @override
  String get chatLimitReachedTitle => 'Batas obrolan tercapai';

  @override
  String chatUsageDescription(String used, String limitDisplay, String plan) {
    return 'Anda telah menggunakan $used dari $limitDisplay pada paket $plan.';
  }

  @override
  String resetsInDays(int count) {
    return 'Direset dalam $count hari';
  }

  @override
  String resetsInHours(int count) {
    return 'Direset dalam $count jam';
  }

  @override
  String get resetsSoon => 'Segera direset';

  @override
  String get upgradePlan => 'Upgrade paket';

  @override
  String get billingMonthly => 'Bulanan';

  @override
  String get billingYearly => 'Tahunan';

  @override
  String savePercent(int percent) {
    return 'Hemat ~$percent%';
  }

  @override
  String get popular => 'Populer';

  @override
  String get currentPlan => 'Saat ini';

  @override
  String neoSubtitle(int count) {
    return '$count pertanyaan per bulan';
  }

  @override
  String operatorSubtitle(int count) {
    return '$count pertanyaan per bulan';
  }

  @override
  String chatUsageCost(String used, String limit) {
    return 'Obrolan: $used / $limit digunakan bulan ini';
  }

  @override
  String chatUsageCostNoLimit(String used) {
    return 'Obrolan: $used digunakan bulan ini';
  }

  @override
  String chatUsageMessages(String used, String limit) {
    return 'Obrolan: $used / $limit pesan bulan ini';
  }

  @override
  String chatUsageMessagesNoLimit(String used) {
    return 'Obrolan: $used pesan bulan ini';
  }

  @override
  String get chatQuotaSubtitle => 'AI chat messages used with Omi this month.';

  @override
  String get chatQuotaExceededReply =>
      'Anda telah mencapai batas bulanan. Upgrade untuk terus mengobrol dengan Omi tanpa batasan.';

  @override
  String get voiceResponseAudio => 'Bacakan respons Omi';

  @override
  String get voiceResponseMode => 'Respons suara';

  @override
  String get voiceResponseModeTitle => 'Kapan respons diucapkan';

  @override
  String get voiceResponseOff => 'Mati';

  @override
  String get voiceResponseHeadphonesOnly => 'Hanya headphone';

  @override
  String get voiceResponseAlways => 'Selalu';

  @override
  String get agreeAndContinue => 'Setuju & Lanjutkan';

  @override
  String get startVoiceRecording => 'Mulai rekaman suara';

  @override
  String get startCallRecording => 'Mulai rekaman panggilan';

  @override
  String get mindMap => 'Mind Map';

  @override
  String get voiceMode => 'Mode Suara';

  @override
  String get quickActionAskOmi => 'Tanyakan apa saja kepada Omi';

  @override
  String get record => 'Rekam';

  @override
  String get stop => 'Hentikan';

  @override
  String get recordWithPhoneMic => 'Rekam dengan mikrofon ponsel';

  @override
  String get recordWithPhoneMicSubtitle => 'Rekam dan transkripsikan dengan mikrofon ponsel ini';

  @override
  String get phoneCall => 'Panggilan telepon';

  @override
  String get phoneCallSubtitle => 'Rekam panggilan dengan transkripsi langsung';

  @override
  String get searchActionItems => 'Cari tugas';

  @override
  String get selectActionItems => 'Pilih beberapa';

  @override
  String chooseExportDestination(int count) {
    return 'Ekspor $count item ke…';
  }

  @override
  String get bulkExportInProgress => 'Mengekspor…';

  @override
  String bulkExportSuccess(int count, String platform) {
    return 'Diekspor $count ke $platform';
  }

  @override
  String bulkExportPartial(int success, int total, String platform) {
    return 'Diekspor $success dari $total ke $platform';
  }

  @override
  String get showCompletedTasks => 'Tampilkan selesai';

  @override
  String get hideCompletedTasks => 'Sembunyikan selesai';

  @override
  String get selectAllTasksMenu => 'Pilih semua';

  @override
  String get connectTaskAppToExport => 'Hubungkan aplikasi tugas di Pengaturan untuk mengekspor';

  @override
  String get connectAction => 'Hubungkan';

  @override
  String get deselectAllTasksMenu => 'Batalkan pilihan semua';

  @override
  String get bulkExportAlreadyExported => 'Semua tugas yang dipilih sudah diekspor';

  @override
  String get bulkDeleteFailed => 'Tidak dapat menghapus tugas. Silakan coba lagi.';

  @override
  String get deleteRecap => 'Hapus ringkasan';

  @override
  String get deleteRecapConfirmTitle => 'Hapus ringkasan ini?';

  @override
  String get deleteRecapConfirmBody =>
      'Ringkasan ini akan dihapus permanen. Percakapan asli dari hari itu tidak terpengaruh.';

  @override
  String get deleteRecapAction => 'Hapus';

  @override
  String get recapDeletedSnackbar => 'Ringkasan dihapus';

  @override
  String get recapDeleteFailed => 'Tidak dapat menghapus ringkasan. Coba lagi nanti.';

  @override
  String get syncStatusBackedUp => 'Sudah dicadangkan';

  @override
  String get syncStatusBackingUp => 'Menyinkronkan…';

  @override
  String get syncStatusWaiting => 'Menunggu sinkronisasi';

  @override
  String get syncStatusAutoUploadOff => 'Unggah otomatis nonaktif';

  @override
  String get autoUploadOffCustomStt =>
      'Unggah otomatis nonaktif karena Anda memakai penyedia transkripsi sendiri. “Sinkronkan” mengirim rekaman ini ke Omi.';

  @override
  String get autoUploadOffAutoSync =>
      'Unggah otomatis nonaktif karena “Sinkronisasi otomatis” dimatikan. “Sinkronkan” mengirim rekaman ini ke Omi.';

  @override
  String get syncStatusRetrying => 'Gagal diproses — mencoba lagi';

  @override
  String get syncStatusFailed => 'Unggahan gagal';

  @override
  String get syncStatusFileUnavailable => 'File tidak tersedia';

  @override
  String get noRecordingsYet => 'Belum ada rekaman';

  @override
  String get syncInProgress => 'Sinkronisasi berlangsung';

  @override
  String get syncStatusUploaded => 'Diunggah · diproses di Omi';

  @override
  String get deleteWhileProcessingTitle => 'Masih diproses';

  @override
  String get deleteWhileProcessingMessage =>
      'Rekaman ini sudah diunggah dan sedang diproses Omi. Menghapusnya di sini menghapus salinan di ponsel. Jika pemrosesan gagal, Omi tidak dapat mencoba lagi dari ponsel ini.';

  @override
  String get syncCardAllBackedUp => 'Semua rekaman tersinkron';

  @override
  String syncCardReadyCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count rekaman siap disinkronkan',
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
      other: '$count rekaman perlu perhatian',
    );
    return '$_temp0';
  }

  @override
  String get syncFlowIntro =>
      'Rekaman ditransfer dari perangkat Anda ke ponsel ini dan disimpan secara lokal, lalu diunggah ke server Omi tempat rekaman ditranskripsi dan diubah menjadi percakapan.';

  @override
  String get syncStepUpload => 'Sinkronkan';

  @override
  String get syncStepUploadDesc => 'Rekamanmu dikirim ke server Omi';

  @override
  String get syncStepProcess => 'Transkripsi';

  @override
  String get syncStepProcessDesc => 'Omi mengubah audio menjadi percakapan';

  @override
  String get syncStepBackedUp => 'Percakapan siap';

  @override
  String get syncStepBackedUpDesc => 'Temukan di Percakapan';

  @override
  String get syncFailureFootnote =>
      'Jika pemrosesan gagal, rekaman akan dicoba ulang otomatis pada sinkronisasi berikutnya.';

  @override
  String get syncStatusConversationCreated => 'Percakapan dibuat';

  @override
  String get syncCardUploadingTitle => 'Mengunggah ke Omi';

  @override
  String get syncCardDownloadingTitle => 'Mengunduh dari perangkat Anda';

  @override
  String syncCardDownloadPercent(int percent) {
    return '$percent%';
  }

  @override
  String syncCardDownloadPercentSpeed(int percent, String speed) {
    return '$percent% · $speed KB/s';
  }

  @override
  String get syncStatusOnDevice => 'Di perangkat Anda';

  @override
  String get syncStatusDownloadingFromDevice => 'Mengunduh dari perangkat Anda';

  @override
  String get noSyncedRecordingsYet => 'Belum ada rekaman yang tersinkronisasi';

  @override
  String get morePaymentMethodsComingSoon => 'Metode pembayaran lainnya segera hadir';

  @override
  String get syncProcessingBackgroundHint => 'Ini berlanjut di latar belakang — Anda dapat meninggalkan layar ini.';

  @override
  String get syncCardRateLimited => 'Batas penggunaan wajar tercapai — sinkronisasi akan dilanjutkan secara otomatis';

  @override
  String get syncCardThrottlePaused => 'Sinkronisasi dijeda sebentar — akan dilanjutkan secara otomatis';

  @override
  String get syncCardBackendBusy => 'Unggahan dijeda untuk sementara';

  @override
  String get syncCardPausedOnPhone => 'Audio Anda tersimpan di ponsel ini.';

  @override
  String get unableToDetermineFirmwareVersion => 'Tidak dapat menentukan versi firmware saat ini';

  @override
  String get applyCodeToCurrentPlan => 'Terapkan ke Paket Saat Ini';

  @override
  String get monthlyProCodeOnly => 'Kode ini untuk paket bulanan Omi Pro.';

  @override
  String subscriptionCodeResult(String result) {
    String _temp0 = intl.Intl.selectLogic(
      result,
      {
        'applied': 'Kode diterapkan ke paket Anda saat ini.',
        'refused': 'Kode ini tidak dapat diterapkan. Periksa kode dan paket yang diperlukan.',
        'conflict': 'Kode sudah digunakan atau paket Anda sudah mendapat diskon.',
        'rateLimited': 'Terlalu banyak percobaan. Tunggu dan coba lagi nanti.',
        'other': 'Kode tidak dapat diterapkan. Silakan coba lagi.',
      },
    );
    return '$_temp0';
  }

  @override
  String get promoCode => 'Kode promo';

  @override
  String get enterPromoCode => 'Masukkan kode promo';

  @override
  String get invalidPromotionCode => 'Kode promo tidak valid.';

  @override
  String get backgroundModeTitle => 'Mode Latar Belakang';

  @override
  String get backgroundModeDescription => 'Biarkan Omi tetap merekam meskipun aplikasi ditutup sepenuhnya.';

  @override
  String get backgroundModeUnavailable =>
      'Mode Latar Belakang tidak tersedia karena tidak ada perangkat kompatibel yang terhubung. Hubungkan perangkat Omi, OpenGlass, atau Friend Pendant untuk menggunakan fitur ini.';

  @override
  String get regenerateRecap => 'Buat ulang ringkasan';

  @override
  String get recapRegeneratedSnackbar => 'Ringkasan dibuat ulang';

  @override
  String get recapRegenerateFailed => 'Tidak dapat membuat ulang ringkasan. Coba lagi nanti.';

  @override
  String get recapRegenerateCooldown => 'Mohon tunggu beberapa detik sebelum membuat ulang.';

  @override
  String get recapRegenerateNoConversations => 'Tidak ada percakapan untuk diringkas pada hari ini.';

  @override
  String get syncCustomSttWarningTitle => 'Sinkronisasi memakai transkripsi Omi';

  @override
  String get syncCustomSttWarningMessage =>
      'Anda memakai penyedia transkripsi sendiri. Menyinkronkan rekaman ini akan mentranskripsikannya di server Omi dan dihitung dalam batas transkripsi paket Anda.';

  @override
  String get transcribeLaterTitle => 'Transkripsi Nanti';

  @override
  String get transcribeLaterDescription =>
      'Rekam sekarang, transkripsikan kapan pun Anda mau. Sampai saat itu, audio tetap di ponsel Anda.';

  @override
  String get transcribeLaterNote =>
      'Berfungsi dengan mikrofon ponsel serta perangkat Omi dan Limitless. Audio tetap berada di ponsel Anda sampai Anda memilih untuk mengunggahnya.';

  @override
  String get transcribeLaterStorageFull =>
      'Penyimpanan ponsel Anda hampir penuh, jadi perekaman dijeda. Kosongkan ruang atau unggah rekaman Anda, lalu perekaman akan dilanjutkan secara otomatis.';

  @override
  String get recordingMode => 'Mode perekaman';

  @override
  String get captureModeLater => 'Nanti';

  @override
  String get captureModeLiveDescription => 'Transkripsikan secara langsung saat Anda berbicara.';

  @override
  String get captureModeLaterDescription => 'Simpan audio sekarang dan transkripsikan kapan saja.';

  @override
  String get unmute => 'Bunyikan';

  @override
  String get newRecording => 'Rekaman baru';

  @override
  String get transcribeLaterPaused => 'Dijeda — audio tidak sedang direkam';

  @override
  String get memoryThisDevice => 'Perangkat ini';

  @override
  String get memoryThisIphone => 'iPhone ini';

  @override
  String get memoryThisPhone => 'Ponsel ini';

  @override
  String get memoryProvenanceMac => 'Mac';

  @override
  String get memoryProvenanceIphone => 'iPhone';

  @override
  String get memoryProvenanceAndroid => 'Android';

  @override
  String get deviceTutorial => 'Cara Menggunakan Omi';

  @override
  String get deviceOnboardingAskQuestionTitle => 'Ajukan Pertanyaan ke Omi';

  @override
  String get deviceOnboardingAskQuestionSubtitle =>
      'Tekan tombol sekali, ucapkan pertanyaan Anda, lalu tekan lagi setelah selesai';

  @override
  String get deviceOnboardingProcessingQuestion => 'Sedang berpikir…';

  @override
  String get deviceOnboardingListening => 'Mendengarkan…';

  @override
  String get deviceOnboardingTurnOffTitle => 'Matikan';

  @override
  String get deviceOnboardingTurnOnTitle => 'Nyalakan';

  @override
  String get deviceOnboardingTurnOffSubtitle => 'Tahan tombol selama 3 detik';

  @override
  String get deviceOnboardingTurnOnSubtitle => 'Tekan tombol untuk menyalakannya kembali';

  @override
  String get deviceOnboardingHoldButtonHint => 'Tahan tombol dengan kuat hingga lampu mati';

  @override
  String get deviceOnboardingStatusConnected => 'Terhubung';

  @override
  String get deviceOnboardingStatusConnectedDone => 'Terhubung!';

  @override
  String get deviceOnboardingStatusDisconnected => 'Terputus';

  @override
  String get deviceOnboardingStatusTurningOff => 'Mematikan…';

  @override
  String get deviceRecordingAfterSetup => 'Setelah penyiapan, tekan tombol Omi dua kali untuk mulai merekam.';

  @override
  String get deviceRecordingAutomatic => 'Selalu aktif';

  @override
  String get deviceRecordingAutomaticHint => 'Omi merekam secara otomatis.';

  @override
  String get deviceRecordingChoiceFailed =>
      'Kami tidak dapat memastikan apakah Omi sedang merekam. Periksa koneksi Anda dan coba lagi.';

  @override
  String get deviceRecordingChoiceTitle => 'Kapan Omi merekam?';

  @override
  String get deviceRecordingOnDemand => 'Saat diperlukan';

  @override
  String get deviceRecordingOnDemandHint =>
      'Saat ponsel terhubung, tekan tombol Omi dua kali untuk memulai atau menjeda rekaman.';

  @override
  String get deviceOnboardingDoubleTapTitle => 'Sesuaikan Ketuk Dua Kali';

  @override
  String get deviceOnboardingEndConversation => 'Akhiri Percakapan';

  @override
  String get deviceOnboardingEndConversationDesc => 'Menyimpan percakapan ini dan memulai percakapan baru';

  @override
  String get deviceOnboardingMuteUnmute => 'Bisukan / Aktifkan';

  @override
  String get deviceOnboardingMuteUnmuteDesc => 'Aktifkan atau nonaktifkan mikrofon';

  @override
  String get deviceOnboardingStarConversation => 'Bintangi Percakapan Berlangsung';

  @override
  String get deviceOnboardingStarConversationDesc => 'Tandai percakapan sebagai penting';

  @override
  String get deviceOnboardingSingleTapHint => 'Itu hanya satu ketukan — coba ketuk dua kali dengan cepat!';

  @override
  String get deviceOnboardingTryDoubleTap => 'Coba sekarang! Ketuk Omi Anda dua kali';

  @override
  String get deviceOnboardingContinue => 'Lanjutkan';

  @override
  String get deviceOnboardingFinish => 'Selesai';

  @override
  String get deviceOnboardingIntroTitle => 'Kenali Omi Anda';

  @override
  String get deviceOnboardingIntroSubtitle => 'Tur singkat dan praktis.';

  @override
  String get deviceOnboardingIntroDuration => 'Sekitar 2 menit';

  @override
  String quoteJumpToTime(String duration) {
    return 'Lompat ke $duration';
  }

  @override
  String get quoteShowSources => 'Tampilkan sumber';

  @override
  String get jumpToLatestMessage => 'Lompat ke pesan terbaru';

  @override
  String get latest => 'Terbaru';

  @override
  String get flashFirmware => 'Flash Firmware';

  @override
  String get pendantRecordingTitle => 'Merekam di liontin';

  @override
  String get pendantRecordingNote =>
      'Liontin Anda merekam secara mandiri. Rekaman disinkronkan ke ponsel Anda selama aplikasi terbuka.';

  @override
  String get pendantSyncingRecordings => 'Menyinkronkan rekaman dari liontin Anda…';

  @override
  String pendantMinutesStored(int minutes) {
    return '~$minutes mnt tersimpan';
  }

  @override
  String get pendantStorageAlmostFull =>
      'Penyimpanan liontin hampir penuh — biarkan aplikasi tetap terbuka untuk menyinkronkan.';

  @override
  String get connectRayBanMeta => 'Hubungkan Ray-Ban Meta';

  @override
  String get raybanMetaSetupDescription =>
      'Gunakan kacamata Ray-Ban Meta Anda sebagai perangkat perekam Omi untuk percakapan dan konteks visual. Omi akan membuka aplikasi Meta AI untuk menautkan kacamata Anda.';

  @override
  String get raybanMetaOpenMetaAI => 'Hubungkan melalui Meta AI';

  @override
  String get raybanMetaWaitingForMetaAI => 'Selesaikan penyambungan di aplikasi Meta AI, lalu kembali ke sini.';

  @override
  String get raybanMetaCheckAgain => 'Periksa Lagi';

  @override
  String get raybanMetaAllowCamera => 'Izinkan Kamera pada Kacamata';

  @override
  String get raybanMetaCameraExplanation =>
      'Omi menggunakan kamera kacamata Anda untuk menambahkan foto ke percakapan Anda. Anda dapat melewati ini dan hanya menggunakan audio.';

  @override
  String get raybanMetaSkipForNow => 'Lewati untuk Sekarang';

  @override
  String get raybanMetaAudioOnlyTitle => 'Mode audio saja Ray-Ban Meta';

  @override
  String get raybanMetaAudioOnlyExplanation =>
      'Versi Omi ini dapat menggunakan mikrofon kacamata Anda melalui Bluetooth. Pengambilan foto memerlukan versi developer Meta dari Omi.';

  @override
  String get raybanMetaMusicPauseNote => 'Musik di ponsel Anda dijeda saat mikrofon kacamata sedang digunakan.';

  @override
  String get raybanMetaContinue => 'Lanjutkan';

  @override
  String get raybanMetaCapturePhoto => 'Ambil Foto';

  @override
  String get raybanMetaPhotoRequested => 'Foto diminta — akan muncul di percakapan Anda.';

  @override
  String get raybanMetaMicrophoneReady => 'Mikrofon siap';

  @override
  String get raybanMetaImageCaptureReady => 'Pengambilan gambar siap';

  @override
  String get raybanMetaImageCaptureUnavailable => 'Tidak tersedia dalam mode audio saja';

  @override
  String get raybanMetaCamera => 'Kamera';

  @override
  String errorConnectingRayBanMeta(String error) {
    return 'Kesalahan saat menghubungkan ke Ray-Ban Meta: $error';
  }

  @override
  String get deviceStorageTitle => 'Penyimpanan perangkat';

  @override
  String deviceStoragePercentFull(int percent) {
    return '$percent% penuh';
  }

  @override
  String deviceStorageUsedOfTotal(String used, String total) {
    return '$used dari $total terpakai';
  }

  @override
  String deviceStorageFree(String free) {
    return '$free tersisa';
  }

  @override
  String get deviceStorageNearlyFull => 'Perangkat hampir penuh — sinkronkan untuk mengosongkan ruang.';

  @override
  String get phoneMicOfflineFallbackMessage =>
      'Tidak ada koneksi — merekam secara lokal. Akan ditranskripsikan saat Anda kembali daring.';

  @override
  String get dataEncryptedBanner =>
      'Data Anda diamankan secara default dengan enkripsi kuat, dan Anda mengendalikan bagaimana data disimpan dan digunakan.';

  @override
  String get sttModelAccuracy => 'Akurasi';

  @override
  String get whisperModelSizeBase => 'Dasar';

  @override
  String get cloudTranscription => 'Transkripsi cloud';

  @override
  String get sttProviderDeepgram => 'Deepgram';

  @override
  String get deleteOnDeviceModel => 'Hapus Model';

  @override
  String get deleteOnDeviceModelConfirm => 'Hapus model ini?';

  @override
  String get onDeviceModelDownloaded => 'Terunduh';

  @override
  String get sttModelFaster => 'Lebih cepat';

  @override
  String get sttFilterAuto => 'Otomatis';

  @override
  String get sttModelHigher => 'Lebih tinggi';

  @override
  String get whisperModelSizeLarge => 'Besar';

  @override
  String get sttModelLower => 'Lebih rendah';

  @override
  String get whisperModelSizeMedium => 'Sedang';

  @override
  String get onDeviceModelDeleted => 'Model dihapus';

  @override
  String get onDeviceModelDownloadFailed => 'Unduhan model gagal';

  @override
  String get onDeviceModelDownloadFailedDesc => 'Gagal mengunduh model Whisper. Silakan coba lagi.';

  @override
  String get onDeviceModelDownloadSuccess => 'Model terunduh';

  @override
  String get onDeviceModelDownloadSuccessDesc => 'Model Whisper berhasil diunduh';

  @override
  String get onDeviceModelSize => 'Ukuran Model';

  @override
  String get sttNone => 'Tidak ada';

  @override
  String get onDeviceTranscription => 'Transkripsi di perangkat';

  @override
  String get onDeviceTranscriptionDesc => 'Transkripsi diproses secara lokal di perangkat Anda';

  @override
  String get sttModelSlower => 'Lebih lambat';

  @override
  String get whisperModelSizeSmall => 'Kecil';

  @override
  String get sttProviderSoniox => 'Soniox';

  @override
  String get speechToTextProvider => 'Penyedia ucapan-ke-teks';

  @override
  String get speechToTextProviderDesc => 'Pilih layanan yang digunakan untuk transkripsi';

  @override
  String get sttProviderSpeechmatics => 'Speechmatics';

  @override
  String get sttModelSpeed => 'Kecepatan';

  @override
  String get whisperModelSizeTiny => 'Sangat kecil';

  @override
  String get transcriptionLanguage => 'Bahasa transkripsi';

  @override
  String get transcriptionLanguageDesc => 'Pilih bahasa untuk transkripsi ucapan';

  @override
  String get whisperModel => 'Model Whisper';

  @override
  String get whisperModelDesc => 'Pilih model untuk transkripsi di perangkat';

  @override
  String get downgradeToFreemiumTitle => 'Turunkan ke paket gratis?';

  @override
  String get downgradeLimitationsHeading => 'Anda akan mengalami keterbatasan berikut:';

  @override
  String get downgradeLimitBattery => 'Konsumsi baterai 7x lipat';

  @override
  String get downgradeLimitQuality => 'Kualitas transkripsi 30% lebih rendah';

  @override
  String get downgradeLimitDelay => 'Jeda 5-7 detik';

  @override
  String get downgradeLimitSpeakers => 'Tidak dapat mengidentifikasi pembicara';

  @override
  String get downgradeAnyway => 'Tetap Turunkan';

  @override
  String get googleCalendarNotConnected => 'Google Calendar Belum Terhubung';

  @override
  String get googleCalendarConnectPrompt =>
      'Hubungkan Google Calendar Anda untuk menautkan percakapan ke acara kalender.';

  @override
  String linkedToEvent(String title) {
    return 'Ditautkan ke “$title”';
  }

  @override
  String get failedToLinkCalendarEvent => 'Gagal menautkan acara kalender';

  @override
  String get thanksForYourFeedback => 'Terima kasih atas masukan Anda!';

  @override
  String get copyMessage => 'Salin pesan';

  @override
  String get searchSettings => 'Cari pengaturan';

  @override
  String get errorLoadingAudio => 'Gagal memuat audio';

  @override
  String get rayBanMetaMicPickerTitle => 'Pilih mikrofon Ray-Ban Meta Anda';

  @override
  String get rayBanMetaMicPickerDescription =>
      'Pilih mikrofon Bluetooth untuk kacamata Anda. Musik dijeda saat Omi menggunakannya.';

  @override
  String get rayBanMetaMicPickerEmpty =>
      'Tidak ada mikrofon Bluetooth yang ditemukan. Hubungkan kacamata di Pengaturan iPhone, lalu coba lagi.';

  @override
  String get rayBanMetaMicPickerLoadError =>
      'Mikrofon Bluetooth tidak dapat dimuat. Pastikan Bluetooth aktif, lalu coba lagi.';

  @override
  String get rayBanMetaMicPickerConnectError =>
      'Tidak dapat terhubung ke mikrofon tersebut. Pastikan mikrofon terhubung di Pengaturan iPhone.';

  @override
  String get syncStatusTooOld => 'Terlalu lama untuk disinkronkan — Omi tidak dapat menerimanya';

  @override
  String get planSheetChooseYourPlan => 'Pilih paket yang sesuai untuk Anda.';

  @override
  String get availableOnMacMobileWeb => 'Tersedia di Mac, ponsel, dan web';

  @override
  String get popularBadge => 'POPULER';

  @override
  String get worksOnDesktop => 'Berfungsi di desktop';

  @override
  String get noDesktopAccess => 'Tidak berfungsi di desktop';

  @override
  String annualBillingSummary(int months, String price) {
    return '$months bulan / $price';
  }

  @override
  String monthsFreeBadge(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count bulan gratis',
      one: '1 bulan gratis',
    );
    return '$_temp0';
  }

  @override
  String get freemiumLimitsIntro =>
      'Omi gratis, tetapi versi gratis memiliki batasan yang memengaruhi pengalaman Anda:';

  @override
  String get downgradeLimitDelayNotRealTime => 'Jeda 5-7 detik (bukan real-time)';

  @override
  String get downgradeToFreemiumAction => 'Turunkan ke versi gratis';

  @override
  String get getFreeUnlimitedAccess => 'Dapatkan Omi Pro gratis';

  @override
  String get shareDataForTraining => 'Bagikan data untuk pelatihan';

  @override
  String get yourRequestUnderReview => 'Permintaan Anda sedang ditinjau';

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
    return 'Tentang: $title';
  }

  @override
  String get askAboutThisConversation => 'Tanyakan tentang ini';

  @override
  String get sendRawAudioToOmi => 'Kirim audio mentah ke Omi';

  @override
  String get sendRawAudioToOmiDescription =>
      'Jika dinonaktifkan, salinan audio langsung tidak lagi dikirim bersama transkrip dari penyedia Anda. Pertanyaan suara dan fitur lain masih dapat mengirim audio ke Omi.';

  @override
  String get findDevice => 'Temukan';

  @override
  String get diagnosticsShareFailed => 'Tidak dapat membagikan diagnostik. Silakan coba lagi.';

  @override
  String get appDisabledTitle => 'Aplikasi ini dinonaktifkan dan tidak dapat dipasang.';

  @override
  String get appDisabledWebhookFailures =>
      'Endpoint-nya gagal selama 72 jam berturut-turut, sehingga pengiriman dihentikan.';

  @override
  String get appDisabledGeneric => 'Aplikasi ini dinonaktifkan oleh Omi.';

  @override
  String get appDisabledOwnerHint =>
      'Perbaiki endpoint terlebih dahulu — mengaktifkan kembali akan memeriksa ulang setiap URL yang dikonfigurasi.';

  @override
  String get appReEnable => 'Aktifkan kembali';

  @override
  String get appReEnableFailedTitle => 'Gagal mengaktifkan kembali';

  @override
  String get appReEnableFailedBody => 'Aplikasi ini tidak dapat diaktifkan kembali. Silakan coba lagi.';

  @override
  String appDisabledOn(String date) {
    return 'Dinonaktifkan pada $date.';
  }

  @override
  String appDisabledLastError(String error) {
    return 'Kesalahan terakhir: $error.';
  }

  @override
  String get prerecordedTranscript => 'Prarekam';

  @override
  String get pendantRecordingSyncBlocked =>
      'Pendant masih merekam, jadi audio yang tersimpan tidak dapat ditransfer. Tekan tombol Pendant untuk menghentikan perekaman, lalu sinkronkan lagi.';

  @override
  String get pendantFullSyncBlocked =>
      'Penyimpanan Pendant penuh dan masih dalam mode perekaman, sehingga audio yang tersimpan tidak dapat ditransfer. Tekan tombol Pendant untuk menghentikan perekaman, lalu sinkronkan lagi.';

  @override
  String speechProfileOwnerTitle(String name) {
    return 'Profil Suara $name';
  }

  @override
  String get play => 'Putar';

  @override
  String get redo => 'Rekam ulang';

  @override
  String get answerWithYourVoice => 'Jawab dengan suara Anda:';

  @override
  String get speechProfileTopicLocation => 'Di mana Anda tinggal?';

  @override
  String get speechProfileTopicWork => 'Apa pekerjaan Anda?';

  @override
  String get speechProfileTopicGoal => 'Apa tujuan jangka panjang Anda?';

  @override
  String get transcriptionNoAudio => 'Transkripsi tidak menerima audio';

  @override
  String get tapPlusToStartRecording => 'Ketuk tombol rekam untuk mulai merekam';

  @override
  String get chatBlockTask => 'Tugas';

  @override
  String get chatBlockGoal => 'Tujuan';

  @override
  String get chatBlockConversation => 'Percakapan';

  @override
  String get chatBlockMemory => 'Memori';

  @override
  String get chatBlockPerson => 'Orang';

  @override
  String get chatBlockUndone => 'Dibatalkan';

  @override
  String get chatBlockUndoFailed => 'Tidak dapat membatalkan perubahan itu';

  @override
  String get chatBlockQuestion => 'Pertanyaan';

  @override
  String get chatBlockOpenInGoals => 'Buka di Tujuan';

  @override
  String get chatBlockOpenConversation => 'Buka percakapan';

  @override
  String get chatBlockOpenInMemories => 'Buka di Memori';

  @override
  String get chatBlockUnavailable => 'Tidak lagi tersedia';

  @override
  String get chatBlockRecommendedNextSteps => 'Langkah berikutnya yang disarankan';

  @override
  String get couldNotLoadMemories => 'Tidak dapat memuat kenangan';

  @override
  String get couldNotLoadKnowledgeGraph => 'Tidak dapat memuat graf pengetahuan';

  @override
  String get speechToTextUnavailableDesc =>
      'Konversi suara ke teks sedang tidak tersedia. Periksa koneksi internet dan pengaturan pengenalan suara perangkat Anda, lalu coba lagi.';

  @override
  String get speechProfileEnrollmentPrompt =>
      'Agar Omi tahu suara mana yang milikmu — bicarakan apa saja selama sekitar 5 detik.';

  @override
  String get home => 'Beranda';

  @override
  String get failedToUpdateBaselineStatus => 'Kenangan ini tidak dapat diperbarui. Coba lagi.';

  @override
  String get unstarConversation => 'Hapus bintang percakapan';

  @override
  String get moreOptions => 'Opsi lainnya';

  @override
  String get filterByDate => 'Filter berdasarkan tanggal';

  @override
  String get memoryGraph => 'Graf memori';

  @override
  String voiceRecognitionStatus(String status) {
    String _temp0 = intl.Intl.selectLogic(
      status,
      {
        'ready': 'Suara siap dikenali',
        'saved_sample_awaiting_embedding': 'Sampel tersimpan; pemrosesan suara masih diperlukan',
        'not_learned': 'Suara belum dipelajari',
        'other': 'Status suara tidak diketahui',
      },
    );
    return '$_temp0';
  }

  @override
  String get tagSpeakerIncludingLaterSpeech => 'Tandai juga ucapan berikutnya dari pembicara ini';

  @override
  String get updateSummaryWithNewNames => 'Perbarui ringkasan dengan nama baru';

  @override
  String get syncStatusUnsupportedAudio => 'Audio tidak terbaca — tidak bisa disinkronkan';

  @override
  String chatStarterPrompt(String kind) {
    String _temp0 = intl.Intl.selectLogic(
      kind,
      {
        'capabilities': 'Apa yang bisa kamu lakukan untukku?',
        'goal': 'Bantu aku menetapkan tujuan',
        'activity': 'Ringkas aktivitas terbaruku',
        'improve': 'Bagaimana aku bisa menjadi lebih baik?',
        'other': '',
      },
    );
    return '$_temp0';
  }

  @override
  String get nextWeek => 'Minggu depan';

  @override
  String get clearSearch => 'Hapus pencarian';

  @override
  String get filterBySpeaker => 'Filter menurut pembicara';

  @override
  String get notNow => 'Nanti Saja';

  @override
  String get discard => 'Buang';

  @override
  String get keepEditing => 'Lanjutkan Mengedit';

  @override
  String get discardChangesTitle => 'Buang Perubahan?';

  @override
  String get discardChangesMessage => 'Perubahan yang belum disimpan akan hilang.';

  @override
  String get pause => 'Jeda';

  @override
  String deleteConversationsTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Hapus $count Percakapan?',
      one: 'Hapus 1 Percakapan?',
    );
    return '$_temp0';
  }

  @override
  String get deleteConversationsMessage =>
      'Tugas, audio, dan kenangan terkait juga dihapus. Kenangan yang Anda tulis atau edit tetap tersimpan.';

  @override
  String conversationsDeletedCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count percakapan dihapus',
      one: '1 percakapan dihapus',
    );
    return '$_temp0';
  }

  @override
  String conversationsMovedCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count percakapan dipindahkan',
      one: '1 percakapan dipindahkan',
    );
    return '$_temp0';
  }

  @override
  String get failedToMoveConversations => 'Tidak dapat memindahkan percakapan';

  @override
  String discardedConversationTitle(String duration) {
    return 'Dibuang · $duration';
  }

  @override
  String get noConversationsHeroMessage =>
      'Percakapan yang Anda rekam muncul di sini. Ketuk tombol rekam di Beranda untuk merekam yang pertama.';

  @override
  String get conversationMap => 'Peta Percakapan';

  @override
  String conversationCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count percakapan',
      one: '1 percakapan',
    );
    return '$_temp0';
  }

  @override
  String taskCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count tugas',
      one: '1 tugas',
    );
    return '$_temp0';
  }

  @override
  String get skipBack10Seconds => 'Mundur 10 detik';

  @override
  String get skipForward10Seconds => 'Maju 10 detik';

  @override
  String get failedToShareRecap => 'Tidak dapat membagikan rekap';

  @override
  String get captureOfflineBuffering => 'Offline, menyangga';

  @override
  String captureOfflineBufferingFor(int minutes) {
    return 'Offline, menyangga · $minutes mnt';
  }

  @override
  String get memoryDetailsTitle => 'Memori';

  @override
  String get editMemoryTitle => 'Edit Memori';

  @override
  String get newMemoryTitle => 'Memori Baru';

  @override
  String get memoryReadOnlyHint => 'Memori ini disimpan sebagai riwayat dan tidak dapat diedit.';

  @override
  String get openConversation => 'Buka percakapan';

  @override
  String get memoryGraphTitle => 'Grafik Memori';

  @override
  String get memoryReviewTitle => 'Hal yang saya pelajari hari ini';

  @override
  String get memoryReviewRight => 'Benar';

  @override
  String get memoryReviewWrong => 'Salah';

  @override
  String get memoryReviewFix => 'Perbaiki';

  @override
  String get memoryReviewConfirmed => 'Dikonfirmasi.';

  @override
  String get memoryReviewDropped => 'Dihapus dari kenanganmu.';

  @override
  String get memoryReviewUpdated => 'Diperbarui.';

  @override
  String get memoryReviewSaveFailed => 'Gagal menyimpan, coba lagi';

  @override
  String get indentTask => 'Menjorok';

  @override
  String get outdentTask => 'Kurangi indentasi';

  @override
  String get goalDeleted => 'Target dihapus';

  @override
  String get sharedTasksAcceptFailed => 'Tidak dapat menerima tugas ini. Mungkin Anda sudah menerima bagikan ini.';

  @override
  String get pausePlayback => 'Jeda';

  @override
  String get deleteSample => 'Hapus sampel';

  @override
  String get deletePersonTitle => 'Hapus Orang?';

  @override
  String get deletePersonLabel => 'Hapus orang';

  @override
  String get noPeopleYet => 'Belum Ada Orang';

  @override
  String deleteTasksTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Hapus $count Tugas?',
      one: 'Hapus 1 Tugas?',
    );
    return '$_temp0';
  }

  @override
  String tasksCountLabel(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count tugas',
      one: '1 tugas',
    );
    return '$_temp0';
  }

  @override
  String homeUnresolvedTasks(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Anda memiliki $count tugas yang belum selesai',
      one: 'Anda memiliki 1 tugas yang belum selesai',
    );
    return '$_temp0';
  }

  @override
  String sharedTasksAdded(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count tugas ditambahkan ke daftar Anda',
      one: '1 tugas ditambahkan ke daftar Anda',
    );
    return '$_temp0';
  }

  @override
  String sharedTasksAddButton(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Tambahkan $count Tugas',
      one: 'Tambahkan 1 Tugas',
    );
    return '$_temp0';
  }

  @override
  String sharedTasksTitle(String name, int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count tugas',
      one: '1 tugas',
    );
    return '$name membagikan $_temp0';
  }

  @override
  String exportedToPlatform(String platform) {
    return 'Diekspor ke $platform';
  }

  @override
  String taskDueDate(String date) {
    return 'Jatuh tempo $date';
  }

  @override
  String get linkEvent => 'Tautkan Acara';

  @override
  String get noCalendarEventsNearby => 'Tidak ada acara kalender di sekitar waktu ini.';

  @override
  String get suggestedEvent => 'Disarankan';

  @override
  String get openInGoogleCalendar => 'Buka di Google Kalender';

  @override
  String get shareWithAttendees => 'Bagikan dengan Peserta';

  @override
  String get unlinkCalendarEvent => 'Putuskan Tautan Acara Kalender';

  @override
  String meetingNotesSubject(String title) {
    return 'Catatan: $title';
  }

  @override
  String get previousResult => 'Hasil sebelumnya';

  @override
  String get nextResult => 'Hasil berikutnya';

  @override
  String get playFromHere => 'Putar dari sini';

  @override
  String get shareConversationQuestion => 'Bagikan Percakapan?';

  @override
  String get conversationTasksEmptyMessage => 'Tugas dari percakapan ini akan muncul di sini.';

  @override
  String get noPendingTasks => 'Tidak ada tugas tertunda';

  @override
  String nCompleted(int count) {
    return '$count selesai';
  }

  @override
  String get identifySpeaker => 'Identifikasi pembicara';

  @override
  String get couldNotLoadCheckout => 'Tidak dapat memuat halaman pembayaran. Periksa koneksi Anda dan coba lagi.';

  @override
  String get phoneFreeCallLimitReached => 'Batas panggilan gratis bulanan tercapai. Akan diatur ulang bulan depan.';

  @override
  String get couldNotLoadImportHistory => 'Tidak dapat memuat riwayat impor';

  @override
  String get phoneCallButton => 'Panggil';

  @override
  String get searchContacts => 'Cari kontak';

  @override
  String get phoneContactsAccessTitle => 'Izinkan Akses Kontak';

  @override
  String get phoneSelectCountryTitle => 'Pilih Negara';

  @override
  String get phoneNoVerifiedNumbersTitle => 'Tidak Ada Nomor Terverifikasi';

  @override
  String get phoneNoVerifiedNumbersMessage => 'Verifikasi nomor Anda untuk menelepon melalui Omi.';

  @override
  String get phoneDeleteNumberFailed => 'Tidak dapat menghapus nomor ini';

  @override
  String get forgetDeviceConfirmTitle => 'Lupakan Perangkat?';

  @override
  String get forgetDeviceConfirmMessage => 'Omi akan berhenti terhubung ke perangkat ini.';

  @override
  String get deviceForgottenMessage => 'Perangkat dilupakan';

  @override
  String get unpairDeviceConfirmTitle => 'Putuskan Pasangan Perangkat?';

  @override
  String get rollBack => 'Kembalikan';

  @override
  String dataRateKbps(String rate) {
    return '$rate kbps';
  }

  @override
  String get diagnosticsExportTitle => 'Diagnostik Perangkat Omi';

  @override
  String get diagnosticsFailBadge => 'Gagal';

  @override
  String diagnosticsReconnectedIn(String duration) {
    return 'tersambung kembali dalam $duration';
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
  String get sttLanguageFollowsPrimary => 'Mengikuti bahasa utama Anda';

  @override
  String get creatorPayouts => 'Pembayaran Kreator';

  @override
  String get sttLanguageOverride => 'Timpa';

  @override
  String get sttUsePrimaryLanguage => 'Gunakan Bahasa Utama';

  @override
  String sttPrimaryLanguageUnsupported(String language, String fallback) {
    return 'Penyedia ini tidak mendukung $language, jadi menggunakan $fallback.';
  }

  @override
  String deviceRamBelowMinimum(String ram) {
    return 'RAM terdeteksi: $ram GB. Minimum yang disarankan: 4 GB.';
  }

  @override
  String olderIphoneModelDetected(String model) {
    return 'Model terdeteksi: $model (lebih lama dari iPhone XS). Pengenalan di perangkat mungkin lebih lambat.';
  }

  @override
  String get copyLogs => 'Salin Log';

  @override
  String get openProviderDocs => 'Buka Dokumentasi';

  @override
  String get getApiKey => 'Dapatkan Kunci API';

  @override
  String get showApiKey => 'Tampilkan Kunci API';

  @override
  String get hideApiKey => 'Sembunyikan Kunci API';

  @override
  String removeVocabularyWord(String word) {
    return 'Hapus $word';
  }

  @override
  String vocabularyWordCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count kata',
      one: '1 kata',
    );
    return '$_temp0';
  }

  @override
  String phoneFreeCallsRemaining(int remaining, int limit) {
    return 'Tersisa $remaining dari $limit panggilan gratis bulan ini';
  }

  @override
  String phoneFreeCallsRemainingWithMax(int remaining, int limit, int minutes) {
    return 'Tersisa $remaining dari $limit panggilan gratis bulan ini · maks. $minutes menit per panggilan';
  }

  @override
  String get appCreators => 'Kreator Aplikasi';

  @override
  String get homeScreen => 'Layar Utama';

  @override
  String get phoneCalls => 'Panggilan Telepon';

  @override
  String get vadGate => 'VAD Gate';

  @override
  String get vadGateDescription => 'Melewati audio senyap sebelum transkripsi untuk menekan biaya.';

  @override
  String get flashCustomFirmware => 'Flash Firmware Kustom';

  @override
  String get flashCustomFirmwareDescription => 'Flash build firmware kustom';

  @override
  String get selectFirmwareZip => 'Pilih file ZIP firmware';

  @override
  String get customFirmwareWarning =>
      'Firmware kustom dapat merusak perangkat Anda. Pastikan ini build firmware Omi yang valid, dan jangan putuskan sambungan selama pembaruan.';

  @override
  String get firmwareFlashed => 'Firmware terpasang';

  @override
  String get deviceWillRestart => 'Perangkat Anda akan dimulai ulang.';

  @override
  String get exportFailedTryAgain => 'Ekspor gagal. Silakan coba lagi.';

  @override
  String firmwareFlashTarget(String deviceName) {
    return 'Perangkat: $deviceName';
  }

  @override
  String get keepSubscription => 'Pertahankan Langganan';

  @override
  String get couldNotLoadPage => 'Tidak dapat memuat halaman ini. Periksa koneksi Anda dan coba lagi.';

  @override
  String leaveFlowStepOf(int current, int total) {
    return 'Langkah $current dari $total';
  }

  @override
  String get sharedTasksLinkExpired => 'Tugas bersama ini tidak ditemukan atau tautannya sudah kedaluwarsa.';

  @override
  String get sharedTasksUnknownSender => 'Seseorang';

  @override
  String get allow => 'Izinkan';

  @override
  String get permissionAllowed => 'Diizinkan';

  @override
  String get permissionBlockedHint => 'Dinonaktifkan di Pengaturan. Izinkan di sana untuk menggunakannya.';

  @override
  String get useDifferentAccount => 'Gunakan Akun Lain';

  @override
  String onboardingStepOf(int current, int total) {
    return 'Langkah $current dari $total';
  }

  @override
  String get onboardingCompleteMessage =>
      'Biarkan Omi berjalan selama beberapa hari. Percakapan, kenangan, dan tugasmu akan mulai terisi.';

  @override
  String get cantFindDeviceHint =>
      'Tidak menemukan perangkat? Pastikan perangkat menyala dan dekat ponsel, lalu pindai lagi.';

  @override
  String get scanAgain => 'Pindai Lagi';

  @override
  String get howToPair => 'Cara Memasangkan';

  @override
  String get contactSupportAction => 'Hubungi Dukungan';

  @override
  String deviceOfflineWakeHint(String deviceName) {
    return '$deviceName sedang offline. Tekan tombolnya untuk membangunkannya, lalu coba lagi.';
  }

  @override
  String batteryLevelSemantics(int level) {
    return 'Baterai $level%';
  }

  @override
  String get updateOmiGlassFirmware => 'Perbarui Firmware OmiGlass';

  @override
  String get deviceConnecting => 'Menghubungkan…';

  @override
  String get recordOptionsTip => 'Tips: ketuk panah pada tombol rekam untuk merekam panggilan telepon.';

  @override
  String get firmwareUpdateFailedTitle => 'Pembaruan Gagal';

  @override
  String get firmwareUpdateFailedMessage =>
      'Pembaruan tidak selesai. Perangkat Anda masih memakai firmware saat ini dan aman digunakan. Pastikan terisi daya dan dekat ponsel, lalu coba lagi.';

  @override
  String get firmwareDownloadFailedMessage =>
      'Pembaruan tidak dapat diunduh dan perangkat Anda tidak berubah. Periksa koneksi internet, lalu coba lagi.';

  @override
  String get firmwareBatteryUnavailable =>
      'Level baterai belum tersedia. Tunggu sebentar dan sambungkan kembali jika masih seperti ini.';

  @override
  String firmwareBatteryTooLow(int level) {
    return 'Baterai $level%. Isi daya perangkat minimal 30% sebelum memperbarui.';
  }

  @override
  String get startUpdate => 'Mulai Pembaruan';

  @override
  String get otaNotSupported => 'Firmware ini tidak dapat diperbarui melalui Wi-Fi.';

  @override
  String otaConnectFailed(String deviceName) {
    return 'Tidak dapat terhubung ke $deviceName. Biarkan tetap menyala dan dekat, lalu coba lagi.';
  }

  @override
  String get otaUpdateUnavailable => 'Pembaruan ini belum tersedia saat ini. Coba lagi nanti.';

  @override
  String get otaStarting => 'Memulai pembaruan…';

  @override
  String get otaStartFailed => 'Tidak dapat memulai pembaruan. Periksa nama dan kata sandi Wi-Fi, lalu coba lagi.';

  @override
  String otaRebooting(String deviceName) {
    return '$deviceName sedang dimulai ulang dengan firmware baru.';
  }

  @override
  String get otaUpdateCancelled => 'Pembaruan dibatalkan';

  @override
  String get cancelUpdate => 'Batalkan Pembaruan';

  @override
  String get otaKeepNearby => 'Selama pembaruan, biarkan perangkat menyala dan dekat, dan jangan tutup aplikasi.';

  @override
  String get otaWifiConnecting => 'Menghubungkan ke Wi-Fi…';

  @override
  String get otaWifiConnected => 'Terhubung ke Wi-Fi';

  @override
  String get otaWifiFailed => 'Tidak dapat bergabung ke Wi-Fi. Periksa nama jaringan dan kata sandi.';

  @override
  String get otaDownloadFailed => 'Unduhan firmware gagal. Periksa koneksi Wi-Fi dan coba lagi.';

  @override
  String get otaInstallFailed => 'Instalasi gagal. Perangkat Anda masih memakai firmware saat ini.';

  @override
  String otaUpdatedMessage(String deviceName) {
    return '$deviceName sudah diperbarui dan akan memulai ulang sendiri.';
  }

  @override
  String get showPassword => 'Tampilkan kata sandi';

  @override
  String get hidePassword => 'Sembunyikan kata sandi';

  @override
  String get appNotFoundOrRemoved => 'Aplikasi ini tidak lagi tersedia';

  @override
  String get startupFailedTitle => 'Omi tidak dapat memulai';

  @override
  String get startupFailedMessage => 'Terjadi kesalahan saat Omi memulai. Periksa koneksi Anda, lalu coba lagi.';

  @override
  String get startupFailedConfigMessage =>
      'Build Omi ini memiliki masalah konfigurasi. Ini bukan masalah pada perangkat Anda. Hubungi dukungan dan sertakan detail di bawah ini.';

  @override
  String get discardRecordingTitle => 'Buang Rekaman?';

  @override
  String get discardRecordingMessage =>
      'Sampel suara Anda belum tersimpan. Jika Anda keluar sekarang, itu akan dibuang.';

  @override
  String get keepRecording => 'Lanjutkan Merekam';

  @override
  String get view => 'Lihat';

  @override
  String appDataAccessTitle(String appName) {
    return 'Izinkan akses $appName?';
  }

  @override
  String appDataAccessMessage(String appName) {
    return '$appName akan menerima percakapan, memori, dan rekaman Anda di server pengembangnya. Omi tidak bertanggung jawab atas cara data itu digunakan di sana.';
  }

  @override
  String appDisabledNamed(String appName) {
    return '$appName dinonaktifkan';
  }

  @override
  String appRatingCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count rating',
      one: '1 rating',
    );
    return '$_temp0';
  }

  @override
  String previewImageLabel(int index, int total) {
    return 'Tangkapan layar $index dari $total';
  }

  @override
  String chatWithApp(String appName) {
    return 'Chat dengan $appName';
  }

  @override
  String appSettingsLabel(String appName) {
    return 'Pengaturan $appName';
  }

  @override
  String get appOptions => 'Opsi aplikasi';

  @override
  String get cancelSubscriptionKeepAccessMessage => 'Anda tetap memiliki akses hingga akhir periode tagihan saat ini.';

  @override
  String get chatSendMessage => 'Kirim pesan';

  @override
  String get chatAddAttachment => 'Tambah lampiran';

  @override
  String get removeAttachment => 'Hapus lampiran';

  @override
  String get chatRemoveSelectedText => 'Hapus teks kutipan';

  @override
  String get chatOfflineHint => 'Anda sedang offline. Sambungkan kembali untuk mengirim pesan.';

  @override
  String get chatReplyFailed => 'Omi tidak dapat membalas. Periksa koneksi Anda lalu coba lagi.';

  @override
  String disableAppNamed(String appName) {
    return 'Nonaktifkan $appName';
  }

  @override
  String get whatWentWrong => 'Apa yang salah?';

  @override
  String get selectAReason => 'Pilih alasan';

  @override
  String get submit => 'Kirim';

  @override
  String get feedbackReasonTooVerbose => 'Terlalu bertele-tele';

  @override
  String get feedbackReasonIncorrect => 'Salah atau dibuat-buat';

  @override
  String get feedbackReasonNotHelpful => 'Tidak membantu atau tidak relevan';

  @override
  String get feedbackReasonIgnoredInstructions => 'Tidak mengikuti instruksi';

  @override
  String get additionalFeedbackOptional => 'Masukan tambahan (opsional)';

  @override
  String get helpful => 'Membantu';

  @override
  String daySummaryForDate(String date) {
    return 'Ringkasan Hari · $date';
  }

  @override
  String get chatStarterYesterday => 'Apa yang saya lakukan kemarin?';

  @override
  String get chatStarterDoDifferently => 'Apa yang bisa saya lakukan secara berbeda hari ini?';

  @override
  String get chatStarterTeachMe => 'Bisakah kamu mengajariku sesuatu yang baru?';

  @override
  String get thinking => 'Berpikir';

  @override
  String get couldNotLoadWhatsNew => 'Tidak dapat memuat yang baru';

  @override
  String get githubRepositoryUrl => 'URL Repositori GitHub';

  @override
  String get githubRepositoryUrlHint => 'Tautan ke repositori kode sumber aplikasi Anda';

  @override
  String get triggerEvents => 'Peristiwa Pemicu';

  @override
  String get noAppsInCategoryYet => 'Belum Ada Aplikasi di Kategori Ini';

  @override
  String get scopes => 'Cakupan';

  @override
  String get aiAppGeneratorBannerTitle => 'Buat aplikasi dengan AI dalam satu ketukan';

  @override
  String get refreshManifest => 'Muat ulang manifest';

  @override
  String versionLabel(String version) {
    return 'Versi $version';
  }

  @override
  String appUsersCount(int count) {
    return '$count+ pengguna';
  }

  @override
  String get discovery => 'Temuan';

  @override
  String get chatBlockShowMore => 'Tampilkan Lebih Banyak';

  @override
  String get chatBlockShowLess => 'Tampilkan Lebih Sedikit';

  @override
  String get triggerEvent => 'Peristiwa Pemicu';

  @override
  String get webhookUrl => 'URL Webhook';

  @override
  String get appHomeUrl => 'URL Beranda Aplikasi';

  @override
  String get authUrl => 'URL Autentikasi';

  @override
  String get setupCompletedUrl => 'URL Penyiapan Selesai';

  @override
  String get chatToolsManifestUrl => 'URL Manifes Alat Obrolan';

  @override
  String get invalidWebhookUrlError => 'Masukkan URL webhook yang valid';

  @override
  String get githubRepositoryUrlRequired => 'URL repositori GitHub wajib diisi';

  @override
  String get removeScreenshot => 'Hapus tangkapan layar';

  @override
  String get addScreenshot => 'Tambahkan tangkapan layar';

  @override
  String get aiGenRegenerateIcon => 'Buat ulang ikon';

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
  String get generateDescription => 'Buat deskripsi';

  @override
  String get selectImageFileTitle => 'Pilih file gambar';

  @override
  String get selectThumbnailImageTitle => 'Pilih gambar mini';

  @override
  String get appIdNotFoundError => 'ID Aplikasi tidak ditemukan';

  @override
  String get manifestRefreshedSuccess => 'Manifest berhasil dimuat ulang';

  @override
  String get manifestRefreshFailed => 'Gagal memuat ulang manifest';

  @override
  String get captureRecordingsSheetTitle => 'Rekaman percakapan ini';

  @override
  String get captureRecordingSeparate => 'Pisahkan…';

  @override
  String get captureRecordingSeparateTitle => 'Pisahkan rekaman ini?';

  @override
  String captureRecordingSeparateMessage(String recording) {
    return '$recording akan tampil sebagai percakapan tersendiri dan tidak akan dikelompokkan lagi dengan acara ini.';
  }

  @override
  String get captureRecordingSeparateConfirm => 'Pisahkan';

  @override
  String get captureRecordingSeparateFailed => 'Tidak dapat memisahkan. Coba lagi.';

  @override
  String get captureRecordingOpenFailed => 'Tidak dapat membuka rekaman ini.';

  @override
  String get captureRecordingViewing => 'Anda sedang melihat rekaman ini';

  @override
  String captureRecordedBy(String devices) {
    return 'Direkam oleh $devices';
  }

  @override
  String get captureSourceDesktop => 'Desktop';

  @override
  String get renameConversation => 'Ganti nama';

  @override
  String captureRecordingsCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count rekaman',
      one: '1 rekaman',
    );
    return '$_temp0';
  }

  @override
  String get captureSourcePendant => 'Liontin';

  @override
  String get conversationDeveloperTools => 'Alat pengembang di percakapan';

  @override
  String get conversationDeveloperToolsDescription => 'Tampilkan Salin ID Percakapan dan Uji Prompt di menu percakapan';

  @override
  String participantsSummary(String name, int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count lainnya',
      many: '$count lainnya',
      few: '$count lainnya',
      one: '1 lainnya',
    );
    return '$name + $_temp0';
  }

  @override
  String get recordingAndTranscription => 'Perekaman & Transkripsi';

  @override
  String get notificationsAndDisplay => 'Notifikasi & Tampilan';

  @override
  String get helpAndAbout => 'Bantuan & Tentang';

  @override
  String get speakerTagPromptTitle => 'Bantu Omi mengenali suara';

  @override
  String get speakerTagPromptIsThisYou => 'Apakah ini kamu?';

  @override
  String speakerTagPromptIsThisPerson(String name) {
    return 'Apakah ini $name?';
  }

  @override
  String get speakerTagPromptWhoIsThis => 'Siapa ini?';

  @override
  String get speakerTagPromptThatsMe => 'Itu saya';

  @override
  String get speakerTagPromptNotMe => 'Bukan saya';

  @override
  String get speakerTagPromptSomeoneNew => 'Orang baru';

  @override
  String get speakerTagPromptDontKnow => 'Orang yang tidak saya kenal';

  @override
  String get speakerTagPromptNotSure => 'Tidak yakin';

  @override
  String get speakerTagPromptPlayClip => 'Putar klip';

  @override
  String get speakerTagPromptSaveVoicesTitle => 'Ingat suara orang yang Anda beri nama';

  @override
  String get speakerTagPromptSaveVoicesBody =>
      'Omi menyimpan sampel suara singkat agar bisa mengenali mereka lain kali. Anda bisa mengubahnya kapan saja di Pengaturan.';

  @override
  String get speakerTagPromptThanks => 'Terima kasih! Omi akan makin pandai mengenali suara.';

  @override
  String get speakerTagPromptNameHint => 'Namanya';

  @override
  String get speakerTagPromptClipUnavailable => 'Tidak dapat memutar klip ini';

  @override
  String get speakerTagPromptAnswerFailed => 'Tidak dapat menyimpan. Silakan coba lagi.';

  @override
  String get voiceSettingsAskToTag => 'Minta saya menandai suara';

  @override
  String get voiceSettingsAskToTagSubtitle =>
      'Sesekali, Omi akan bertanya siapa yang berbicara dalam percakapan terbaru Anda';

  @override
  String get voiceSettingsSaveOthersSubtitle =>
      'Saat Anda memberi nama seseorang, Omi menyimpan sampel suara singkat agar bisa mengenalinya lain kali';

  @override
  String get leaveBlank => 'Biarkan kosong';

  @override
  String get mcpOAuthSetup =>
      'Di claude.ai, tambahkan konektor kustom dan tempel URL server. Jika Claude meminta OAuth Client ID tingkat lanjut, gunakan nilai di bawah ini dan biarkan secret kosong — jangan pernah menggunakan kunci API MCP Anda sebagai secret OAuth.';

  @override
  String get claudeCode => 'Claude Code';

  @override
  String get addToClaudeCodeConfig => 'Tambahkan ke ~/.claude.json';

  @override
  String get claudeDesktopConnectorSetup =>
      'Di Claude Desktop → Settings → Connectors, tambahkan konektor kustom dan tempel URL server. Jika Claude meminta OAuth Client ID tingkat lanjut, gunakan nilai di bawah ini dan biarkan secret kosong — jangan pernah menggunakan kunci API MCP Anda sebagai secret OAuth.';

  @override
  String get transcriptionUnavailableRecordingContinues =>
      'Transkripsi tidak tersedia, perekaman berlanjut di perangkat dan akan diproses nanti';

  @override
  String transcriptionsPendingFraction(int pending, int total) {
    return 'Transkripsi tertunda $pending/$total';
  }

  @override
  String get captureSourceCall => 'Panggilan';

  @override
  String get captureSourcePhoneMic => 'Mikrofon ponsel';

  @override
  String captureStatusWithSource(String status, String source) {
    return '$status · $source';
  }

  @override
  String get resume => 'Lanjutkan';

  @override
  String get finish => 'Selesai';

  @override
  String get pendantPausedResumesWhenYouFinish => 'Liontin dijeda · lanjut saat Anda selesai';

  @override
  String get pendantIsListeningTitle => 'Liontin Anda sedang mendengarkan';

  @override
  String get oneSourceAtATime => 'Omi merekam dari satu sumber dalam satu waktu.';

  @override
  String get recordWithPhoneInstead => 'Rekam dengan ponsel saja';

  @override
  String get pendantPausesUntilYouFinish => 'Liontin dijeda sampai Anda selesai';

  @override
  String get pendantPausesDuringCall => 'Liontin dijeda selama panggilan';

  @override
  String get keepUsingPendant => 'Tetap pakai liontin';

  @override
  String get recordWith => 'Rekam dengan';

  @override
  String get moreWaysToRecord => 'Cara lain untuk merekam';

  @override
  String get openCall => 'Buka panggilan';

  @override
  String get captureRecoveryBannerTitle => 'Omi tidak mengirim audio';

  @override
  String get phoneRecordingBlockedByPendantBatch =>
      'Hentikan Transcribe Later di pendant Anda sebelum merekam dengan ponsel.';

  @override
  String get captureNotTranscribing => 'Tidak mentranskripsi';

  @override
  String get captureAudioSavedTranscribesLater => 'Audio disimpan, ditranskripsi nanti';

  @override
  String get captureBannerTryReconnect => 'Coba sambungkan kembali';

  @override
  String get captureBannerRetrySync => 'Coba sinkronkan lagi';

  @override
  String get captureWedgeBleExplanation =>
      'Sambungan Bluetooth ke Omi Anda terhenti, sehingga audio tidak sampai ke aplikasi. Omi terus merekam di perangkat dan akan disinkronkan setelah sambungan pulih. Mencoba lagi menyambungkan ulang tautan; jika terus gagal, periksa perangkat Anda di Setelan > Perangkat.';

  @override
  String get captureConnecting => 'Menyambungkan…';

  @override
  String get captureNoAudioDetail => 'Pendant terhubung, tetapi tidak ada audio yang mencapai ponsel Anda';

  @override
  String get captureIngressNeedsReconnect => 'Audio tidak mencapai aplikasi — sambungkan ulang Omi Anda';

  @override
  String get captureIngressNeedsReconnectExplanation =>
      'Aplikasi tidak lagi bisa menerima audio dari perangkat Omi dan tidak dapat memulihkan koneksi secara otomatis. Putuskan lalu sambungkan kembali perangkat — dari pengaturan perangkat, atau dengan mematikan lalu menyalakannya. Audio yang tersimpan di perangkat akan disinkronkan nanti.';

  @override
  String get captureStillRecording => 'Masih merekam';

  @override
  String get captureMicInUseElsewhere => 'Mikrofon dipakai aplikasi lain';

  @override
  String get captureMicInterruptedDetail =>
      'Panggilan atau aplikasi lain sedang memakai mikrofon, jadi Omi tidak bisa mendengar sekarang. Omi akan lanjut sendiri saat mikrofon sudah bebas. Semua yang direkam sebelumnya aman.';

  @override
  String get captureCustomSttUnreachableDetail =>
      'Layanan ucapan-ke-teks kustom Anda tidak dapat dijangkau. Omi menyimpan audio di ponsel ini dan mengirimnya saat layanan kembali. Tidak ada yang hilang.';

  @override
  String get captureStarting => 'Memulai…';

  @override
  String get capturePhoneStorageFull => 'Penyimpanan ponsel penuh';

  @override
  String get captureStorageAlmostFull => 'Penyimpanan hampir penuh';

  @override
  String participantsSummaryUncounted(String name) {
    return '$name dan lainnya';
  }

  @override
  String get deviceOnboardingVoiceReplyTitle => 'Dengarkan jawaban Omi';

  @override
  String get deviceOnboardingVoiceReplySample => 'Baik. Rapat Anda berikutnya dimulai dua puluh menit lagi.';

  @override
  String get deviceOnboardingAllSetTitle => 'Semua Sudah Siap';

  @override
  String get deviceOnboardingAllSetSubtitle => 'Ketuk baris untuk meninjau atau mengubahnya.';

  @override
  String get deviceOnboardingAllSetSinglePressBadge => '1×';

  @override
  String get deviceOnboardingAllSetDoublePressBadge => '2×';

  @override
  String get deviceOnboardingVoiceReplySubtitle =>
      'Saat Anda bertanya dengan tombol tersebut, Omi dapat membacakan jawabannya dengan lantang.';

  @override
  String get deviceOnboardingVoiceReplyPreviewIdle => 'Dengarkan jawaban terakhir Anda';

  @override
  String get deviceOnboardingVoiceReplyPreviewPlaying => 'Memutar jawaban terakhir Anda...';

  @override
  String deviceOnboardingVoiceReplyPreviewThroughDevice(String device) {
    return 'Melalui $device';
  }

  @override
  String get deviceOnboardingVoiceReplyPreviewThroughPhoneSpeaker => 'Melalui speaker telepon';

  @override
  String get deviceOnboardingVoiceReplyPreviewThroughCurrentOutput => 'Melalui output audio saat ini';

  @override
  String get deviceOnboardingVoiceReplyOffDescription => 'Jawaban tetap ada di layar. Tidak ada yang diucapkan.';

  @override
  String get deviceOnboardingVoiceReplyHeadphonesDescription =>
      'Pribadi. Berbicara hanya melalui AirPods, Bluetooth atau headphone berkabel.';

  @override
  String get deviceOnboardingVoiceReplyAlwaysDescription =>
      'Menggunakan speaker telepon saat tidak ada headphone yang tersambung.';

  @override
  String get deviceOnboardingVoiceReplyStatusOff => 'Omi akan tetap diam. Jawaban masih muncul di aplikasi.';

  @override
  String deviceOnboardingVoiceReplyStatusHeadphonesConnected(String device) {
    return '$device terhubung. Omi akan berbicara di sini.';
  }

  @override
  String get deviceOnboardingVoiceReplyStatusHeadphonesDisconnected =>
      'Tidak ada headphone yang terhubung. Omi tetap diam sampai Anda menghubungkan beberapa.';

  @override
  String deviceOnboardingVoiceReplyStatusAlwaysHeadphones(String device) {
    return 'Memutar hingga $device.';
  }

  @override
  String get deviceOnboardingVoiceReplyStatusAlwaysSpeaker => 'Dimainkan dengan suara keras melalui speaker telepon.';

  @override
  String deviceOnboardingVoiceReplySettingsHint(String settings, String voiceResponse) {
    return 'Anda dapat mengubahnya kapan saja di $settings › $voiceResponse';
  }

  @override
  String deviceOnboardingAllSetReplayHint(String settings, String deviceSettings, String deviceTutorial) {
    return 'Putar ulang tur ini kapan saja di $settings › $deviceSettings › $deviceTutorial';
  }

  @override
  String get deviceOnboardingVoiceReplyGenericHeadphones => 'Headphone';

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
  String get usageMinutes => 'menit';

  @override
  String get usageWords => 'Words';

  @override
  String get usageTasks => 'Tugas';

  @override
  String get usageMonth => 'Bulan Ini';

  @override
  String get usageYear => 'Tahun Ini';

  @override
  String get usageAll => 'Sepanjang Waktu';

  @override
  String get usageNow => 'now';

  @override
  String get usageChatThisMonth => 'Chat this month';

  @override
  String get appearance => 'Tampilan';

  @override
  String get appearanceSystem => 'Sistem';

  @override
  String get appearanceLight => 'Terang';

  @override
  String get appearanceDark => 'Gelap';

  @override
  String get chatDiscardRecording => 'Buang';

  @override
  String get voiceQuestionNoSpeech => 'Tidak terdengar — coba lagi';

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
  String get feedbackGiveFeedback => 'Beri masukan';

  @override
  String get feedbackAllGood => 'Semua baik-baik saja';

  @override
  String get feedbackChatWithUs => 'Ingin menambahkan detail? Ngobrol dengan kami';

  @override
  String get feedbackReasonSummaryInaccurate => 'Tidak akurat';

  @override
  String get feedbackReasonSummaryIncomplete => 'Tidak lengkap';

  @override
  String get feedbackReasonSummaryIrrelevant => 'Tidak relevan';

  @override
  String get feedbackReasonSummaryWrongContext => 'Konteks salah';

  @override
  String get feedbackReasonSummaryOther => 'Hal lain';

  @override
  String get feedbackReasonRecordingMissingAudio => 'Audio hilang';

  @override
  String get feedbackReasonRecordingPoorTranscription => 'Transkripsi buruk';

  @override
  String get feedbackReasonRecordingWrongSpeaker => 'Pembicara salah';

  @override
  String get feedbackReasonRecordingDelayedOrStuck => 'Tertunda atau macet';

  @override
  String get feedbackReasonRecordingFragmentedOrDuplicated => 'Terfragmentasi atau terduplikasi';

  @override
  String get feedbackReasonRecordingOther => 'Hal lain';

  @override
  String get searchPeople => 'Cari orang';

  @override
  String addQueryAsNewPerson(String query) {
    return 'Tambahkan \"$query\" sebagai orang baru';
  }

  @override
  String showAllPeople(int count) {
    return 'Tampilkan semua $count orang';
  }

  @override
  String chatGreeting(String name) {
    return 'Hai $name, tanyakan apa saja';
  }

  @override
  String get activity => 'Aktivitas';

  @override
  String get places => 'Tempat';

  @override
  String get recaps => 'Ringkasan';

  @override
  String get recent => 'Terbaru';

  @override
  String get searchPartialFailure => 'Beberapa hasil tidak dapat dimuat';

  @override
  String get peopleSearchPlaceholder => 'Cari orang';

  @override
  String get peopleNotHeardYet => 'Belum terdengar';

  @override
  String get peopleRecent => 'Terbaru';

  @override
  String get deletePeopleMessage =>
      'Tindakan ini menghapus sampel suara mereka dan tidak dapat dibatalkan. Ucapan mereka di percakapan sebelumnya menjadi pembicara tanpa nama.';

  @override
  String get personTalkTime => 'Waktu bicara';

  @override
  String get personLastHeard => 'Terakhir terdengar';

  @override
  String deletePeopleTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Hapus $count orang?',
      one: 'Hapus 1 orang?',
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
  String get noMatchingPeople => 'Tidak Ada Orang yang Cocok';

  @override
  String get deselectAll => 'Batalkan Semua';

  @override
  String get voiceRecognitionSettings => 'Pengenalan Suara';

  @override
  String get greetingMorning => 'Selamat pagi';

  @override
  String get greetingAfternoon => 'Selamat siang';

  @override
  String get greetingEvening => 'Selamat malam';

  @override
  String greetingWithName(String greeting, String name) {
    return '$greeting, $name';
  }

  @override
  String get whatDoYouWantToKnow => 'Apa yang ingin Anda ketahui?';

  @override
  String get askSuggestDecide => 'Apa yang saya putuskan hari ini?';

  @override
  String get askSuggestOwe => 'Apa yang masih saya utang ke orang lain?';

  @override
  String get askSuggestNotice => 'Apa yang Omi perhatikan?';

  @override
  String get pastChats => 'Chat sebelumnya';

  @override
  String get newChat => 'Chat baru';

  @override
  String get startFresh => 'Mulai baru';

  @override
  String get noPastChats => 'Chat Anda dengan Omi muncul di sini.';

  @override
  String get deleteChatQuestion => 'Hapus chat ini?';

  @override
  String get deleteChatMessage => 'Chat ini hilang dari chat sebelumnya untuk selamanya.';

  @override
  String get deleteChat => 'Hapus chat';

  @override
  String get appsAskWith => 'Tanya Omi dengan';

  @override
  String conversationsTodayCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count percakapan hari ini.',
      one: '1 percakapan hari ini.',
      zero: 'Tidak ada percakapan hari ini.',
    );
    return '$_temp0';
  }

  @override
  String get meetingScreenshotsTitle => 'Yang ada di layar';

  @override
  String get meetingScreenshotFallbackCaption => 'Tangkapan layar dari rapat ini';

  @override
  String get deleteMeetingScreenshotTitle => 'Hapus tangkapan layar?';

  @override
  String get deleteMeetingScreenshotMessage =>
      'Ini akan menghapus tangkapan layar dari catatan rapat ini. Tindakan ini tidak dapat dibatalkan.';

  @override
  String get conversationSummaryFailed => 'Ringkasan gagal';

  @override
  String get reconnectionsRecent => 'Sambungan ulang (7 hari terakhir)';

  @override
  String get failedConnections => 'Koneksi gagal';

  @override
  String get failedConnectionsRecent => 'Koneksi gagal (7 hari terakhir)';

  @override
  String diagnosticsCountSincePairing(int count) {
    return '$count sejak penyambungan';
  }

  @override
  String get peopleFilterLowConfidence => 'Keyakinan rendah';

  @override
  String get peopleFilterPinned => 'Disematkan';

  @override
  String peoplePinnedCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count disematkan',
      one: '1 disematkan',
    );
    return '$_temp0';
  }

  @override
  String get confidenceConfirmed => 'Terkonfirmasi';

  @override
  String get confidenceLikely => 'Kemungkinan';

  @override
  String get confidenceUnverified => 'Belum diverifikasi';

  @override
  String confidenceMeterLabel(String level) {
    return 'Keyakinan: $level';
  }

  @override
  String confidenceReasonLabeled(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Kamu memberi label $count kali',
      one: 'Kamu memberi label sekali',
    );
    return '$_temp0';
  }

  @override
  String confidenceReasonPicked(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Dipilih di $count saran',
      one: 'Dipilih di 1 saran',
    );
    return '$_temp0';
  }

  @override
  String confidenceReasonAutoConfirmed(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Kamu mengonfirmasi $count label otomatis',
      one: 'Kamu mengonfirmasi 1 label otomatis',
    );
    return '$_temp0';
  }

  @override
  String get confidenceReasonAutoOnly => 'Diberi label otomatis, belum dikonfirmasi';

  @override
  String get confidenceReasonNeverConfirmed => 'Belum pernah dikonfirmasi';

  @override
  String get confidenceReasonCorrected => 'Kamu mengoreksi kecocokannya';

  @override
  String get confidenceReasonVoiceReady => 'suara tersimpan';

  @override
  String get confidenceReasonNeedsVoice => 'belum ada sampel suara';

  @override
  String get confidenceReasonNotHeard => 'belum terdengar';

  @override
  String get confidenceSheetTitle => 'Keyakinan';

  @override
  String confidenceSummaryConfirmed(String name) {
    return 'Omi mengenali suara $name, dan kamu sudah mengonfirmasinya.';
  }

  @override
  String confidenceSummaryLikely(String name) {
    return 'Omi biasanya mengenali suara $name, tetapi kamu baru mengonfirmasinya beberapa kali.';
  }

  @override
  String confidenceSummaryUnverified(String name) {
    return 'Kamu belum memberi label atau mengonfirmasi $name, jadi Omi belum yakin mengenali suaranya.';
  }

  @override
  String get confidenceEvidenceHeader => 'Bukti';

  @override
  String evidenceManualLabels(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Kamu beri label di $count percakapan',
      one: 'Kamu beri label di 1 percakapan',
    );
    return '$_temp0';
  }

  @override
  String evidenceCardConfirms(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Ya pada $count saran',
      one: 'Ya pada 1 saran',
    );
    return '$_temp0';
  }

  @override
  String evidenceCardPicks(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Dipilih di $count saran',
      one: 'Dipilih di 1 saran',
    );
    return '$_temp0';
  }

  @override
  String evidenceAutoConfirmed(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Kamu mengonfirmasi $count label otomatis',
      one: 'Kamu mengonfirmasi 1 label otomatis',
    );
    return '$_temp0';
  }

  @override
  String evidenceAutoCorrected(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Kamu mengubah $count label otomatis ke orang lain',
      one: 'Kamu mengubah 1 label otomatis ke orang lain',
    );
    return '$_temp0';
  }

  @override
  String evidenceAutoUnconfirmed(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count label otomatis belum dikonfirmasi',
      one: '1 label otomatis belum dikonfirmasi',
    );
    return '$_temp0';
  }

  @override
  String get evidenceVoiceReady => 'Sampel suara siap';

  @override
  String get evidenceNoVoice => 'Belum ada sampel suara';

  @override
  String get evidenceNotHeard => 'Belum terdengar di percakapan mana pun';

  @override
  String get evidenceNothing => 'Kamu belum memberi label atau mengonfirmasinya';

  @override
  String get effectCountsALot => 'Sangat membantu';

  @override
  String get effectCounts => 'Membantu';

  @override
  String get effectCountsALittle => 'Sedikit membantu';

  @override
  String get effectBarelyCounts => 'Nyaris tak membantu';

  @override
  String get effectCountsAgainst => 'Merugikan';

  @override
  String get effectNeeded => 'Diperlukan untuk Terkonfirmasi';

  @override
  String get confidenceToReachConfirmed => 'Untuk mencapai Terkonfirmasi';

  @override
  String confidenceNextVoice(String name) {
    return 'Omi juga butuh sampel suara $name. Beri label saat Ingat suara aktif.';
  }

  @override
  String confidenceIsConfirmed(String name) {
    return '$name sudah Terkonfirmasi. Tidak ada yang perlu kamu lakukan lagi.';
  }

  @override
  String get confidenceFootnote =>
      'Label dan konfirmasi darimu paling berpengaruh. Label otomatis hanya sedikit berarti sampai kamu mengonfirmasinya.';

  @override
  String get personWhyConfidence => 'Kenapa?';

  @override
  String pinPersonTitle(String name) {
    return 'Sematkan $name';
  }

  @override
  String get pinAction => 'Sematkan';

  @override
  String get unpinAction => 'Lepas sematan';

  @override
  String personPinnedToast(String name) {
    return '$name disematkan';
  }

  @override
  String personUnpinnedToast(String name) {
    return 'Sematan $name dilepas';
  }

  @override
  String whyConfidenceMenu(String level) {
    return 'Kenapa $level?';
  }

  @override
  String deletePersonNamedTitle(String name) {
    return 'Hapus $name?';
  }

  @override
  String deletePinnedPersonMessage(String name) {
    return '$name disematkan. Sampel suaranya dihapus, Omi berhenti mengenalinya, dan transkrip lama menampilkannya sebagai pembicara tanpa nama. Tindakan ini tidak dapat dibatalkan.';
  }

  @override
  String deleteNamedPerson(String name) {
    return 'Hapus $name';
  }

  @override
  String cleanUpUnsureCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count orang yang Omi ragukan',
      one: '1 orang yang Omi ragukan',
    );
    return '$_temp0';
  }

  @override
  String get cleanUpBannerBody => 'Kebanyakan nama yang salah dengar. Tinjau dan hapus yang bukan orang sungguhan.';

  @override
  String get reviewAction => 'Tinjau';

  @override
  String get cleanUpTitle => 'Bersihkan';

  @override
  String cleanUpLead(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          'Omi ragu soal $count orang ini. Kebanyakan nama yang salah dengar dari transkrip. Hapus centang siapa pun yang ingin kamu pertahankan.',
      one: 'Omi ragu soal orang ini. Hapus centangnya untuk mempertahankannya.',
    );
    return '$_temp0';
  }

  @override
  String get cleanUpPinnedNote => 'Orang yang disematkan tidak pernah ikut dibersihkan.';

  @override
  String deletePeopleCountAction(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Hapus $count orang',
      one: 'Hapus 1 orang',
    );
    return '$_temp0';
  }

  @override
  String peopleDeletedToast(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count orang dihapus',
      one: '1 orang dihapus',
    );
    return '$_temp0';
  }

  @override
  String get cleanUpNothingTitle => 'Tidak ada yang perlu dibersihkan';

  @override
  String get cleanUpNothingMessage => 'Omi sedang tidak ragu soal siapa pun.';

  @override
  String get selectAllSkipsPinned => 'Pilih semua melewati orang yang disematkan. Hapus satu per satu dari halamannya.';

  @override
  String get pinnedNotSelectable => 'Disematkan, tidak bisa dipilih';

  @override
  String get ignoredVoicesTitle => 'Suara yang diabaikan';

  @override
  String get ignoredVoicesSubtitle => 'TV, podcast, dan suara lain yang kamu tandai Bukan orang';

  @override
  String get ignoredVoicesEmpty => 'Tidak ada suara yang diabaikan';

  @override
  String get restoreAction => 'Pulihkan';

  @override
  String get voiceRestoredToast => 'Omi mungkin akan menanyakan suara ini lagi';

  @override
  String get speakerTagPromptSomeoneElse => 'Orang lain…';

  @override
  String get speakerTagPromptNotAPerson => 'Bukan orang';

  @override
  String get speakerTagPromptNotSureAction => 'Tidak yakin';

  @override
  String get speakerTagPromptThatsMeAction => 'Ini saya';

  @override
  String get speakerTagPromptClosestVoices => 'Suara terdekat';

  @override
  String get speakerTagPromptRecentPeople => 'Orang yang baru kamu ajak bicara';

  @override
  String get voiceMatchClose => 'Cocok sekali';

  @override
  String get voiceMatchPossible => 'Mungkin cocok';

  @override
  String get voiceMatchWeak => 'Kurang cocok';

  @override
  String voiceMatchMeterLabel(String level) {
    return 'Kecocokan suara: $level';
  }

  @override
  String get speakerTagPromptHintIdentify => 'Jawabanmu membantu Omi mengenali suara ini lain kali.';

  @override
  String get speakerTagPromptHintOwner => 'Jawabanmu hanya menandai cuplikan yang diputar.';

  @override
  String speakerTagPromptSavedAs(String name) {
    return 'Disimpan sebagai $name';
  }

  @override
  String get speakerTagPromptSavedAsYou => 'Disimpan sebagai kamu';

  @override
  String get speakerTagPromptIgnoredNote => 'Omi tidak akan menanyakan suara ini lagi';

  @override
  String speakerTagPromptLabeledToast(String name) {
    return 'Diberi label $name';
  }

  @override
  String get speakerTagPromptLabeledYouToast => 'Diberi label sebagai kamu';

  @override
  String get speakerTagPromptNotAPersonToast => 'Ditandai bukan orang';

  @override
  String get speakerTagPromptRejectedToast => 'Label dihapus';

  @override
  String get whoIsItTitle => 'Siapa ini?';

  @override
  String get newPersonEllipsis => 'Orang baru…';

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
  String get speakerSuggestionAppliesToSpeaker => 'Berlaku untuk setiap baris dari pembicara ini';

  @override
  String get collapseAction => 'Ciutkan';

  @override
  String get speakerTagPromptNotMeAction => 'Bukan saya';

  @override
  String confidenceNextLabels(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Beri label pada $count percakapan lagi.',
      one: 'Beri label pada 1 percakapan lagi.',
    );
    return '$_temp0';
  }

  @override
  String siriShortcutsSetupHint(String askPhrase, String questionPhrase) {
    return 'Aktifkan Omi di Pintasan → Siri. Ucapkan “$askPhrase” atau “$questionPhrase”, lalu ajukan pertanyaan Anda.';
  }

  @override
  String siriShortcutsSearchHint(String searchPhrase) {
    return ' Anda juga bisa mengatakan “$searchPhrase for what I did today”.';
  }

  @override
  String get updateOmi => 'Perbarui Omi';

  @override
  String updateVersionReady(String version) {
    return 'Versi $version siap';
  }

  @override
  String updateReadyToast(String version) {
    return 'Omi $version siap';
  }

  @override
  String get updateAvailableTitle => 'Pembaruan tersedia';

  @override
  String get updateAvailableMessage => 'Versi baru Omi sudah siap, dengan perbaikan dan peningkatan.';

  @override
  String get updateRequiredTitle => 'Pembaruan diperlukan';

  @override
  String get updateRequiredMessage =>
      'Versi Omi ini tidak lagi didukung. Perbarui untuk terus merekam dan menyinkronkan.';

  @override
  String get exportingAllData =>
      'Mengekspor data Anda… Biarkan Omi tetap terbuka; akun besar bisa memakan waktu beberapa menit.';

  @override
  String transcriptSpeakerCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count pembicara',
      one: '1 pembicara',
    );
    return '$_temp0';
  }

  @override
  String get autoRemoveSyncedCopiesTitle => 'Hapus Salinan Tersinkron Otomatis';

  @override
  String autoRemoveSyncedCopiesDays(int days) {
    return 'Salinan tersinkron dihapus setelah $days hari';
  }

  @override
  String autoRemoveSyncedCopiesDescription(int days) {
    return 'Menghapus salinan lokal $days hari setelah sinkron. Salinan cloud disimpan.';
  }

  @override
  String speakerLabelLinesLabeled(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count baris diberi label',
      one: '1 baris diberi label',
    );
    return '$_temp0';
  }

  @override
  String speakerLabelVoiceStatus(String state) {
    String _temp0 = intl.Intl.selectLogic(
      state,
      {
        'learned': 'Suara dikenali',
        'pending': 'Mempelajari suara…',
        'disabled': 'Penyimpanan suara nonaktif',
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
        'learned': 'Omi akan mengenali $name lain kali.',
        'pending': 'Ini butuh beberapa detik.',
        'disabled': 'Aktifkan penyimpanan suara di Pengaturan agar Omi dapat mengenali $name.',
        'other': 'Omi butuh lebih banyak ucapan jelas dari $name dan akan terus mencoba.',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerLabelEarlierMatches(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Ditemukan di $count percakapan sebelumnya',
      one: 'Ditemukan di 1 percakapan sebelumnya',
    );
    return '$_temp0';
  }

  @override
  String speakerLabelText(String part, String name) {
    String _temp0 = intl.Intl.selectLogic(
      part,
      {
        'likely': 'Mungkin',
        'soundsLike': 'Terdengar seperti $name',
        'notPerson': 'Bukan $name',
        'alsoTitle': 'Apakah ini juga $name?',
        'alsoBody': 'Omi menemukan suara yang sama di percakapan sebelumnya.',
        'confirmed': 'Anda telah mengonfirmasi label ini',
        'other': 'Tinjau',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerLabelTalkTime(String duration) {
    return '$duration dari suara ini';
  }

  @override
  String get findDeviceNoneTitle => 'Kami tidak dapat menemukan Omi Anda';

  @override
  String get findDeviceNoneMessage => 'Nyalakan dan dekatkan ke ponsel Anda.';

  @override
  String get startupFailedDetails => 'Detail';

  @override
  String get couldNotLoadApiKeys => 'Tidak dapat memuat kunci API.';

  @override
  String get speakerTagPromptNoAction => 'Tidak…';

  @override
  String get diagnosticsRightNow => 'Saat Ini';

  @override
  String get diagnosticsLast7Days => '7 Hari Terakhir';

  @override
  String get diagnosticsConnectedFor => 'Terhubung selama';

  @override
  String get diagnosticsVerdictReconnects => 'Tersambung ulang sendiri';

  @override
  String diagnosticsVerdictReconnectsDetail(String duration) {
    return 'Terputus sebentar, kembali dalam sekitar $duration setiap kali';
  }

  @override
  String get diagnosticsVerdictNoDrops => 'Tidak ada pemutusan minggu ini';

  @override
  String get diagnosticsVerdictTrouble => 'Mengalami masalah koneksi';

  @override
  String diagnosticsVerdictTroubleDetail(int count) {
    return 'Koneksi gagal dalam 24 jam terakhir: $count';
  }

  @override
  String get diagnosticsDrops => 'Pemutusan';

  @override
  String diagnosticsDropsPerHour(int count) {
    return 'sekitar $count per jam';
  }

  @override
  String get diagnosticsLongestGap => 'Jeda terlama';

  @override
  String diagnosticsSincePairingSummary(int drops, int failed) {
    return 'Sejak pemasangan: $drops penyambungan ulang, $failed koneksi gagal.';
  }

  @override
  String diagnosticsLastDuration(String duration) {
    return '$duration terakhir';
  }

  @override
  String get chatReplyOffline => 'Tidak dapat terhubung. Periksa koneksi Anda dan coba lagi.';

  @override
  String get chatReplyServerError => 'Terjadi kesalahan di sisi kami. Silakan coba lagi.';

  @override
  String get chatReplyTimeout => 'Respons memakan waktu terlalu lama. Silakan coba lagi.';

  @override
  String get chatReplyNotSignedIn => 'Anda belum masuk. Masuk dan coba lagi.';

  @override
  String get chatAppsLoadFailed => 'Tidak dapat memuat aplikasi chat. Silakan coba lagi.';

  @override
  String get assistantVoiceSettingsTitle => 'Suara';

  @override
  String get assistantVoice => 'Suara Asisten';

  @override
  String get voiceSharedAcrossDevices => 'Pilihan suara Anda dibagikan di seluler dan desktop.';

  @override
  String get readChatRepliesAloud => 'Bacakan balasan chat';

  @override
  String get readChatRepliesAloudDescription => 'Hanya berbicara saat Respons Suara mengizinkannya.';

  @override
  String get voicePreviewSample => 'Hai, saya Omi. Ini suara saya.';

  @override
  String get peopleStatsIncomplete => 'Jumlah mungkin belum lengkap.';

  @override
  String get previousDay => 'Hari sebelumnya';

  @override
  String get nextDay => 'Hari berikutnya';

  @override
  String noTasksOnDate(Object date) {
    return 'Tidak ada tugas pada $date';
  }

  @override
  String get reprocessingConversationProgress => 'Memproses ulang percakapan…';

  @override
  String get conversationReprocessed => 'Percakapan diperbarui';

  @override
  String get loadingTranscript => 'Memuat transkrip…';

  @override
  String get transcriptLoadFailed => 'Tidak dapat memuat transkrip.';

  @override
  String get processingConversationProgress => 'Memproses percakapan…';

  @override
  String get conversationProcessingFailedMessage => 'Percakapan ini tidak dapat diproses.';

  @override
  String get waitForReprocessing => 'Tunggu hingga pemrosesan ulang selesai.';

  @override
  String get unnamedSpeakerLabel => 'Pembicara';

  @override
  String get unresolvedSpeakersNotice => 'Label pembicara mungkin tidak cocok di antara rekaman dalam percakapan ini.';

  @override
  String get unresolvedSpeakersTitle => 'Tentang Label Pembicara';

  @override
  String get unresolvedSpeakersMessage =>
      'Omi tidak dapat membedakan suara lain di seluruh rekaman. Ketuk label pembicara untuk menamai siapa yang berbicara.';

  @override
  String get nameSpeakerTitle => 'Beri Nama Pembicara';

  @override
  String get playbackPreparingAudio => 'Menyiapkan Audio…';

  @override
  String get playbackBackToCurrent => 'Kembali ke Saat Ini';

  @override
  String get playbackAudioUnavailable => 'Audio Tidak Tersedia';

  @override
  String get playbackAudioLoadFailed => 'Audio Tidak Dapat Dimuat';

  @override
  String get playbackAudioNetworkFailed => 'Periksa Koneksi';

  @override
  String get dismiss => 'Tutup';

  @override
  String get showOnLockScreen => 'Tampilkan di layar kunci';

  @override
  String get accountDeletionInProgressSignInAgain =>
      'Akun ini sedang dihapus. Masuk dengan akun lain, atau tunggu beberapa menit lalu coba lagi.';

  @override
  String get onboardingSetupTitle => 'Menyiapkan Omi Anda';

  @override
  String get onboardingSetupSubtitle => 'Beri Omi waktu sejenak untuk personalisasi';

  @override
  String get onboardingSetupStepWorkspace => 'Menyiapkan ruang kerja Anda';

  @override
  String get onboardingSetupStepLanguage => 'Menyesuaikan transkripsi dengan bahasa Anda';

  @override
  String get onboardingSetupStepMemory => 'Menyiapkan memori Anda';

  @override
  String get onboardingSetupStepDevices => 'Menghubungkan perangkat Anda';

  @override
  String get onboardingSetupStepPersonalize => 'Mempersonalisasi pengalaman Anda';

  @override
  String get onboardingRatingPromptTitle => 'Apakah kamu menikmati Omi?';

  @override
  String get onboardingRatingPromptYes => 'Ya';

  @override
  String get onboardingRatingPromptNo => 'Tidak';

  @override
  String get partialRecording => 'Rekaman sebagian';

  @override
  String get importTranscriptFiles => 'File transkrip';

  @override
  String get importTranscriptFilesDescription =>
      'Pilih transkrip SRT, VTT, atau TXT, atau ZIP yang berisi transkrip tersebut';

  @override
  String get importTooManyAttempts => 'Terlalu banyak impor saat ini. Coba lagi nanti.';

  @override
  String get importFileTooLarge => 'File ini terlalu besar untuk diimpor.';

  @override
  String get importUnsupportedFileType => 'Jenis file ini tidak dapat diimpor.';

  @override
  String get reviewTitle => 'Tinjauan';

  @override
  String get reviewEntryTitle => 'Pertanyaan untuk Anda';

  @override
  String reviewRemaining(int count) {
    return '$count tersisa';
  }

  @override
  String get reviewQuestionSpeaker => 'Siapa yang mengatakan ini?';

  @override
  String reviewQuestionSamePerson(String name) {
    return 'Orang yang sama dengan “$name”?';
  }

  @override
  String get reviewSpellingContext => 'Konteks percakapan';

  @override
  String get reviewQuestionSpelling => 'Bagaimana ejaannya?';

  @override
  String get reviewPlayClip => 'Putar klip';

  @override
  String get reviewStopClip => 'Hentikan klip';

  @override
  String get reviewOpenDetailsHint => 'Membuka detail';

  @override
  String get reviewAnswerMe => 'Saya';

  @override
  String get reviewAnswerOther => 'Lainnya';

  @override
  String get reviewAddTask => 'Tambah Tugas';

  @override
  String get reviewAnswerFailed => 'Jawaban Anda tidak dapat disimpan. Coba lagi.';

  @override
  String reviewAnswersConversations(int count) {
    return 'Jawaban ini melabeli $count percakapan';
  }

  @override
  String get reviewUnknownSpeaker => 'Pembicara tidak dikenal';

  @override
  String get reviewNewPersonName => 'Nama mereka';

  @override
  String get reviewSomeoneElse => 'Orang lain…';

  @override
  String get reviewConfirm => 'Konfirmasi';

  @override
  String reviewConfirmPerson(String name) {
    return 'Konfirmasi $name';
  }

  @override
  String get reviewNotSure => 'Tidak yakin';

  @override
  String get reviewOpenConversation => 'Percakapan';

  @override
  String get reviewTaskField => 'Tugas';

  @override
  String get reviewDue => 'Tenggat';

  @override
  String get reviewNoDate => 'Tidak ada';

  @override
  String get reviewProject => 'Proyek';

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
    return 'Percakapan: $count';
  }

  @override
  String get reviewSpellingCustom => 'Ketik sendiri';

  @override
  String get reviewLoadFailed => 'Pertanyaan Anda tidak dapat dimuat.';

  @override
  String get reviewCaughtUpTitle => 'Tidak ada yang perlu dijawab';

  @override
  String get reviewCaughtUpBody => 'Omi hanya akan bertanya di sini saat membutuhkan Anda.';

  @override
  String get reviewRecentChanges => 'Perubahan Terbaru';

  @override
  String get reviewChangeAfter => 'Sesudah';

  @override
  String get reviewChangeBefore => 'Sebelum';

  @override
  String get reviewChangeRemoved => 'Dihapus dari daftar aktif';

  @override
  String get reviewChangesIntro =>
      'Apa yang Omi ubah sendiri dalam 30 hari terakhir. Urungkan apa pun yang terlihat salah.';

  @override
  String get reviewChangeUndone => 'Diurungkan. Omi tidak akan mengulanginya sendiri.';

  @override
  String get reviewChangeFailed => 'Perubahan ini tidak dapat diperbarui. Coba lagi.';

  @override
  String get reviewChangesLoadFailed => 'Perubahan terbaru tidak dapat dimuat.';

  @override
  String get reviewNoChangesTitle => 'Belum ada perubahan';

  @override
  String get reviewNoChangesBody => 'Saat Omi merapikan catatan Anda, perubahannya muncul di sini.';

  @override
  String get reviewChangesSectionTerms => 'Nama dan istilah';

  @override
  String get reviewChangesSectionTitles => 'Judul dan ringkasan';

  @override
  String get reviewChangesSectionOther => 'Perubahan lainnya';

  @override
  String get reviewChangeUndoAll => 'Urungkan semua';

  @override
  String get reviewChangeViewConversation => 'Lihat percakapan';

  @override
  String reviewChangesUndoPartial(int failed, int total) {
    return 'Tidak dapat mengurungkan $failed dari $total. Coba lagi.';
  }

  @override
  String get reviewShowMore => 'Tampilkan Lainnya';

  @override
  String get entityKeptCurrent => 'Dijaga tetap mutakhir oleh Omi';

  @override
  String get entityNotRight => 'Kurang tepat?';

  @override
  String get entityCorrectionTitle => 'Apa yang kurang tepat?';

  @override
  String get entityCorrectionHint => 'Beri tahu Omi apa yang perlu diperbaiki';

  @override
  String get entityCorrectionSaved => 'Terima kasih. Omi akan memperbaikinya.';

  @override
  String get entityCorrectionFailed => 'Koreksi Anda tidak dapat dikirim. Coba lagi.';

  @override
  String get entityLoadFailed => 'Halaman ini tidak dapat dimuat.';

  @override
  String get entityProject => 'Proyek';

  @override
  String get entityProjects => 'Proyek';

  @override
  String get entityDecisions => 'Keputusan';

  @override
  String get entityOpenTasks => 'Tugas terbuka';

  @override
  String get entityOpenThreads => 'Topik terbuka';

  @override
  String entityWaitingOn(String name) {
    return 'Menunggu $name';
  }

  @override
  String entityDue(String date) {
    return 'Tenggat $date';
  }

  @override
  String get entityWhatOmiKnows => 'Yang Omi ketahui';

  @override
  String get entityRecentConversations => 'Percakapan terbaru';

  @override
  String get tasksNoProject => 'Tanpa proyek';

  @override
  String get tasksGroupByProject => 'Kelompokkan menurut Proyek';

  @override
  String get tasksGroupByDate => 'Kelompokkan menurut Tanggal';

  @override
  String get dreamReportTitle => 'Laporan Dream';

  @override
  String get dreamReportLiveBanner =>
      'Dream menerapkan perubahan ini sendiri. Batalkan kapan saja di Perubahan Terbaru.';

  @override
  String get dreamReportRunNow => 'Jalankan Sekarang';

  @override
  String get dreamReportRunLimit => 'Tidak ada sisa jalan manual hari ini';

  @override
  String get dreamReportRunInProgress => 'Satu putaran sedang berjalan. Coba lagi dalam semenit.';

  @override
  String get dreamReportRunFailed => 'Tidak dapat menjalankan Dream. Coba lagi.';

  @override
  String get dreamReportIdle => 'Belum ada yang baru untuk ditinjau.';

  @override
  String get dreamReportLoadFailed => 'Tidak dapat memuat laporan Dream.';

  @override
  String get dreamReportEmptyTitle => 'Belum ada putaran';

  @override
  String get dreamReportEmptyBody =>
      'Dream menjalankan satu putaran di latar belakang begitu aktivitas baru terkumpul, atau setiap kali Anda mengetuk Jalankan Sekarang.';

  @override
  String get dreamReportScheduled => 'Terjadwal';

  @override
  String get dreamReportManual => 'Manual';

  @override
  String dreamReportFailed(String error) {
    return 'Gagal ($error)';
  }

  @override
  String get dreamReportTimedOut => 'Berhenti karena batas waktu';

  @override
  String get dreamReportNothingFound => 'Tidak ada yang perlu diperbaiki';

  @override
  String get dreamReportWouldFix => 'Akan memperbaiki';

  @override
  String get dreamReportFixed => 'Diperbaiki';

  @override
  String get dreamReportWouldAsk => 'Akan bertanya kepadamu';

  @override
  String get dreamReportWouldSuggestTasks => 'Akan menyarankan tugas';

  @override
  String get dreamReportLearnedWords => 'Kata yang dipelajari';

  @override
  String get dreamReportDeletedItem => 'Item dihapus';

  @override
  String dreamReportRunsLeft(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Sisa $count kali jalan manual hari ini',
      one: 'Sisa 1 kali jalan manual hari ini',
    );
    return '$_temp0';
  }

  @override
  String dreamReportFound(int fixes, int asks) {
    String _temp0 = intl.Intl.pluralLogic(
      fixes,
      locale: localeName,
      other: '$fixes perbaikan',
      one: '1 perbaikan',
    );
    String _temp1 = intl.Intl.pluralLogic(
      asks,
      locale: localeName,
      other: '$asks saran',
      one: '1 saran',
    );
    return '$_temp0 · $_temp1';
  }

  @override
  String get speakerTagPromptExcerptSaved => 'Jawaban disimpan untuk cuplikan ini.';

  @override
  String get pinPersonDescription =>
      'Orang yang disematkan tetap di bagian atas daftar Orang-mu dan tidak dihapus oleh Bersihkan.';

  @override
  String get chatAppsProblemFailed => 'Terjadi kesalahan. Coba lagi.';

  @override
  String chatAppsIsConnected(String app) {
    return '$app terhubung';
  }

  @override
  String get chatAppsRefreshFailed => 'Tidak dapat menyegarkan. Menampilkan data terakhir yang tersimpan.';

  @override
  String chatAppsReadOnlyBanner(String app) {
    return 'Hanya-baca. Balas Omi di $app.';
  }

  @override
  String get chatAppsWaitlistConfirmed => 'Terima kasih. WhatsApp akan muncul di sini saat sudah siap.';

  @override
  String get chatAppsUseTelegramForNow => 'Pakai Telegram dulu';

  @override
  String chatAppsCouldNotOpen(String app) {
    return 'Tidak dapat membuka $app. Pastikan aplikasinya sudah terpasang, lalu coba lagi.';
  }

  @override
  String get chatAppsTryPromise => 'Apa yang saya janjikan ke Sam kemarin?';

  @override
  String get chatAppsDoesSave => 'Menyimpan memori dan mengelola tugas Anda';

  @override
  String get chatAppsOnTheList => 'Masuk daftar';

  @override
  String get chatAppsNoChatsTitle => 'Belum ada chat';

  @override
  String chatAppsInChannel(String app) {
    return 'Di $app';
  }

  @override
  String get chatAppsConnectTelegramMessage => 'Omi akan membuka Telegram dengan tautan pribadi yang hanya untuk Anda.';

  @override
  String get chatAppsOpenMessages => 'Buka Pesan';

  @override
  String chatAppsDisconnectTitle(String app) {
    return 'Putuskan koneksi $app?';
  }

  @override
  String get chatAppsPrivateMemoriesSubtitle =>
      'Kesehatan, keuangan, dan apa pun yang Anda tandai pribadi tidak akan muncul di aplikasi chat.';

  @override
  String get chatAppsConnectIMessageMessage =>
      'Kirim satu pesan ke Omi dari nomor yang ingin Anda gunakan. Kode di dalamnya menautkan nomor itu ke akun Anda.';

  @override
  String get chatAppsWhatsAppMessage =>
      'Kami sedang menghadirkan Omi ke WhatsApp. Akan muncul di sini saat sudah siap.';

  @override
  String chatAppsNoChatsMessage(String app) {
    return 'Chat Anda dengan Omi di $app muncul di sini.';
  }

  @override
  String get chatAppsViewChats => 'Lihat chat';

  @override
  String chatAppsDisconnectMessage(String app) {
    return 'Omi akan berhenti membalas di $app dan menghapus riwayat chat yang disimpannya untuknya. Pesan yang sudah ada di $app tetap di sana.';
  }

  @override
  String chatAppsReadOnlyFooter(String app) {
    return 'Chat ini hanya-baca di sini. Balas di $app.';
  }

  @override
  String get chatAppsAddToContacts => 'Tambahkan Omi ke Kontak';

  @override
  String get chatAppsProPerkContext => 'Omi mengingat konteks di semua aplikasi';

  @override
  String get chatAppsWhatsAppMeantime =>
      'Telegram dan iMessage sudah bisa dipakai sekarang, dengan memori dan tugas yang sama.';

  @override
  String get chatAppsComingLater => 'Segera hadir';

  @override
  String get chatAppsProblemRateLimited => 'Terlalu banyak percobaan. Tunggu semenit lalu coba lagi.';

  @override
  String get chatAppsMessage => 'Pesan';

  @override
  String chatAppsOpenApp(String app) {
    return 'Buka $app';
  }

  @override
  String get chatAppsTelegramSubtitle => 'Atur hanya dengan dua ketukan';

  @override
  String get chatAppsLoadFailedTitle => 'Tidak dapat memuat aplikasi chat';

  @override
  String get chatAppsInsights => 'Wawasan dari Omi';

  @override
  String chatAppsShowInAppOff(String app) {
    return 'Nonaktif: Anda hanya melihatnya di $app.';
  }

  @override
  String get chatAppsProPerkText => 'Kirim pesan ke Omi dari Telegram dan iMessage';

  @override
  String get chatAppsVoiceNotesSubtitle => 'Kirim catatan suara dan Omi akan menjawabnya.';

  @override
  String get chatAppsPartOfPro => 'Aplikasi chat adalah bagian dari Omi Pro';

  @override
  String get chatAppsMessagesApp => 'Pesan';

  @override
  String get chatAppsTelegramOtherDevice => 'Telegram di perangkat lain?';

  @override
  String get chatAppsHeroMessage =>
      'Tanyakan tentang hari Anda, simpan memori, dan kelola tugas dari Telegram atau iMessage. Chat Anda tetap berada di aplikasi yang Anda pakai, dan Omi mengingat apa yang Anda bicarakan di mana saja.';

  @override
  String get chatAppsTryRemind => 'Ingatkan saya untuk menelepon Ibu hari Minggu';

  @override
  String get chatAppsChannelsTitle => 'Aplikasi chat';

  @override
  String get chatAppsDoesAnswer => 'Menjawab pertanyaan tentang percakapan dan memori Anda';

  @override
  String chatAppsChannelChats(String app) {
    return 'Chat $app';
  }

  @override
  String get chatAppsIncludedWithPro => 'TERMASUK DALAM OMI PRO';

  @override
  String get chatAppsLink => 'Tautan';

  @override
  String get chatAppsNeverMessagesOthers => 'Tidak pernah mengirim pesan ke orang lain atas nama Anda';

  @override
  String get chatAppsNotConnectedTitle => 'Tidak terhubung';

  @override
  String get chatAppsTelegramPrivacyNote =>
      'Chat Anda dengan Omi juga disimpan oleh Telegram. Omi hanya menjawab Anda, tidak pernah orang lain, dan Anda dapat memutuskan koneksi kapan saja.';

  @override
  String get chatAppsProblemOffline => 'Anda sedang offline. Periksa koneksi Anda lalu coba lagi.';

  @override
  String get chatAppsIMessageSubtitle => 'Kirim pesan ke Omi dari nomor ponsel Anda';

  @override
  String get chatAppsPrivateMemories => 'Simpan memori pribadi di aplikasi';

  @override
  String get chatAppsConnectTelegramTitle => 'Hubungkan Telegram';

  @override
  String get chatAppsInsightsSubtitle => 'Biarkan Omi mengirimkan rangkuman atau wawasan ke sini.';

  @override
  String get chatAppsTelegramWaiting => 'Menunggu Anda mengetuk Mulai di Telegram…';

  @override
  String get chatAppsEntrySubtitle => 'Ngobrol dengan Omi dari aplikasi yang Anda pakai setiap hari.';

  @override
  String chatAppsConnectedAs(String handle) {
    return 'Terhubung sebagai $handle';
  }

  @override
  String get chatAppsProPerkSave => 'Simpan memori dan kelola tugas langsung dari chat';

  @override
  String get chatAppsConnectIMessageTitle => 'Kirim pesan ke Omi untuk terhubung';

  @override
  String get chatAppsWaitingMessage =>
      'Kirim pesan di Pesan. Layar ini akan diperbarui segera setelah Omi menerimanya.';

  @override
  String get chatAppsShowInApp => 'Tampilkan chat ini di aplikasi Omi';

  @override
  String get chatAppsCodeExpiredMessage => 'Dapatkan kode baru lalu kirim dari Pesan.';

  @override
  String get chatAppsNoMessages => 'Tidak ada pesan';

  @override
  String get chatAppsHeroTitle => 'Chat dengan Omi di tempat Anda biasa chat';

  @override
  String get chatAppsEntryRowSubtitle => 'Telegram, iMessage, dan lainnya';

  @override
  String chatAppsCodeExpiresIn(String time) {
    return 'Kode kedaluwarsa dalam $time';
  }

  @override
  String get chatAppsNotConnectedMessage => 'Aplikasi chat ini telah diputuskan koneksinya.';

  @override
  String get chatAppsRepliesOnlyNote => 'Omi hanya membalas Anda. Omi tidak pernah mengirim pesan lebih dulu.';

  @override
  String chatAppsDisconnectFooter(String app) {
    return 'Memutuskan koneksi akan menghapus riwayat yang disimpan Omi untuk $app.';
  }

  @override
  String chatAppsReplyThereAnytime(String app) {
    return 'Kirim pesan ke Omi di $app kapan saja.';
  }

  @override
  String get chatAppsTryAsking => 'Coba tanyakan';

  @override
  String get chatAppsTelegramStepReturn => 'Kembali ke sini. Kami akan memastikan semuanya berhasil.';

  @override
  String get chatAppsDoesFiles => 'Mengirim dan menerima file, foto, dan catatan suara';

  @override
  String get chatAppsTryWeek => 'Rangkum minggu saya dalam tiga baris';

  @override
  String chatAppsChannelFooter(String app) {
    return 'Chat $app Anda tetap berada di $app. Omi tetap tahu apa yang Anda bicarakan di aplikasi dan di aplikasi chat Anda yang lain.';
  }

  @override
  String get chatAppsWhatsAppTitle => 'WhatsApp segera hadir';

  @override
  String get chatAppsCodeExpiredTitle => 'Kode ini sudah kedaluwarsa';

  @override
  String get chatAppsProblemUnavailable => 'Aplikasi chat belum tersedia untuk akun Anda.';

  @override
  String get chatAppsWhatOmiDoes => 'Yang dilakukan Omi di aplikasi chat';

  @override
  String get chatAppsVoiceNotes => 'Catatan suara';

  @override
  String get chatAppsNotAvailableYet => 'Belum tersedia';

  @override
  String get chatAppsOpenMessagesAgain => 'Buka Pesan Lagi';

  @override
  String chatAppsConnectedOn(String date) {
    return 'Terhubung $date';
  }

  @override
  String get chatAppsWaitingTitle => 'Menunggu pesan Anda';

  @override
  String get chatAppsEntryTitle => 'Chat dengan Omi';

  @override
  String get chatAppsTelegramStepOpen => 'Ketuk Buka Telegram di bawah';

  @override
  String get chatAppsShowInAppOn => 'Aktif: chat muncul di aplikasi Omi sebagai chat hanya-baca.';

  @override
  String chatAppsDisconnectChannel(String app) {
    return 'Putuskan koneksi $app';
  }

  @override
  String get chatAppsTelegramStepStart => 'Ketuk Mulai di chat Anda dengan Omi';

  @override
  String get chatAppsLocked => 'Memerlukan Omi Pro';

  @override
  String chatAppsIMessageBody(String code) {
    return 'Halo Omi, kode tautan $code';
  }

  @override
  String chatAppsChatIn(String app) {
    return 'Chat di $app';
  }

  @override
  String get chatAppsContactsApp => 'Kontak';

  @override
  String get chatAppsCodeNote => 'Kode hanya berlaku sekali dan kedaluwarsa dalam 10 menit.';

  @override
  String get chatAppsMoreComing => 'Aplikasi lainnya segera hadir.';

  @override
  String get chatAppsInTheMeantime => 'Sementara itu';

  @override
  String get chatAppsGetNewCode => 'Dapatkan kode baru';

  @override
  String get chatAppsNotifyMe => 'Beri tahu saya';

  @override
  String get chatAppsPrefilled => 'Terisi otomatis';

  @override
  String chatAppsTextThisTo(String address) {
    return 'Tidak terbuka? Kirim ini ke $address';
  }

  @override
  String get chatAppsLinkExpired => 'Tautan itu sudah kedaluwarsa. Ketuk Buka Telegram untuk mendapatkan yang baru.';

  @override
  String chatAppsIMessageTo(String address) {
    return 'Kepada: Omi · $address';
  }

  @override
  String get chatAppsOmiPro => 'OMI PRO';

  @override
  String reviewProposalCloseTask(String task) {
    return 'Tandai “$task” sebagai selesai?';
  }

  @override
  String reviewProposalRetireTask(String task) {
    return 'Hapus tugas “$task”?';
  }

  @override
  String reviewProposalMergePeople(String name, String other) {
    return 'Apakah “$name” orang yang sama dengan “$other”?';
  }

  @override
  String get reviewProposalMergeMemories => 'Gabungkan dua memori duplikat?';

  @override
  String get reviewProposalMemory => 'Perbarui memori ini?';

  @override
  String reviewProposalEntitySummary(String name) {
    return 'Perbarui ringkasan untuk “$name”?';
  }

  @override
  String get reviewProposalGeneric => 'Terapkan perbaikan yang disarankan ini?';

  @override
  String get reviewProposalApply => 'Terapkan';

  @override
  String get reviewProposalSuggested => 'Disarankan';

  @override
  String get reviewQuestionOutOfDate => 'Pertanyaan ini sudah tidak relevan, jadi tidak ada yang berubah.';

  @override
  String get reviewProposalConflict => 'Ini berubah sejak Dream menyarankannya, jadi tidak ada yang diterapkan.';

  @override
  String itemLinkListTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Item',
      one: '1 Item',
      zero: 'Tidak Ada Item',
    );
    return '$_temp0';
  }

  @override
  String get paywallRecommended => 'Direkomendasikan';

  @override
  String get paywallNoPlans => 'Plans aren\'t available right now. Try again in a minute.';

  @override
  String get paywallOtherPlans => 'Lihat semua paket';

  @override
  String get paywallComparePlans => 'Lihat paket';

  @override
  String get paywallYourPlan => 'Paket Anda';

  @override
  String get paywallNotNow => 'Nanti saja';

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
  String get firstCaptureOmi => 'Saya Punya Omi';

  @override
  String get firstCapturePhone => 'This Phone';

  @override
  String get firstCaptureWatch => 'Apple Watch';

  @override
  String get firstCaptureConnectTitle => 'Hubungkan Omi Anda';

  @override
  String get firstCaptureConnectDescription =>
      'Pasangkan Omi Anda, Omi merekam percakapan Anda bebas genggam, sepanjang hari.';

  @override
  String get firstCaptureConnect => 'Hubungkan Omi saya';

  @override
  String get firstCaptureNoDevice => 'Saya belum punya Omi';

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
      'Pastikan Omi Anda terisi daya dan lampunya berwarna merah. Dekatkan ke ponsel Anda dan coba lagi.';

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
  String get paywallOutlineHeadline => 'Jangan pernah melewatkan satu kata pun lagi.';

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
    return 'Gratis $days hari, lalu $price$_temp0';
  }

  @override
  String get paywallTrialBrand => 'Omi Pro';

  @override
  String get paywallPhoneCallsHeadline => 'Rekam panggilan telepon Anda dengan Omi';

  @override
  String get paywallTrialHeadline => 'Begini cara kerja uji coba gratis Anda.';

  @override
  String get paywallTrialSlideSummariesTitle => 'Unlimited ringkasan, selalu terbuka di Pro';

  @override
  String get paywallTrialSlideSummariesBody =>
      'Setiap percakapan menjadi ringkasan yang rapi dengan langkah selanjutnya, agar tidak ada yang terlewat.';

  @override
  String get paywallTrialSlideTranscriptionTitle => 'Transkripsi terbaik di kelasnya';

  @override
  String get paywallTrialChipDetails => 'Menangkap lebih banyak detail';

  @override
  String get paywallTrialChipSpeakers => 'Membedakan pembicara';

  @override
  String get paywallTrialChipNoise => 'Berfungsi di ruangan bising';

  @override
  String get paywallTrialChipAccents => 'Menangani aksen';

  @override
  String get paywallTrialChipJargon => 'Memahami jargon dan nama Anda';

  @override
  String get paywallTrialSlideSpeakersTitle => 'Nama pembicara, terdeteksi otomatis';

  @override
  String get paywallTrialSlideAskTitle => '1.000 pertanyaan per bulan, di semua percakapan';

  @override
  String get paywallTrialBubbleFollowUp => 'Buat draf email tindak lanjut dari rapat ini.';

  @override
  String get paywallTrialBubbleConflicts => 'Ada konflik dengan apa yang John katakan pada hari Selasa?';

  @override
  String get paywallTrialBubbleBlockers => 'Temukan apa pun yang bisa memperlambat kita.';

  @override
  String get paywallTrialSlideAppsTitle => 'Berfungsi dengan aplikasi favorit Anda';

  @override
  String get paywallTrialTodayTitle => 'Hari Ini';

  @override
  String get paywallTrialTodayBody => 'Semua fitur di Pro terbuka.';

  @override
  String paywallTrialFreeDaysTitle(int days) {
    return '+ $days hari gratis';
  }

  @override
  String paywallTrialFreeDaysBody(int days) {
    return '$days hari Omi Pro, dari kami.';
  }

  @override
  String paywallTrialInDaysTitle(int days) {
    return 'Dalam $days hari';
  }

  @override
  String get paywallTrialEndsBody => 'Uji coba berakhir. Anda akan dikenakan biaya kecuali Anda membatalkan.';

  @override
  String get paywallTrialFeatureModels => 'Model AI terbaru';

  @override
  String get paywallTrialProofLabel => 'Kata mereka';

  @override
  String get paywallTrialFeatureAsk => '1.000 pertanyaan ke Omi per bulan';

  @override
  String get paywallTrialBilledMonthly => 'Ditagih bulanan';

  @override
  String get paywallTrialBilledYearly => 'Ditagih tahunan';

  @override
  String paywallTrialCta(String price) {
    return 'Mulai dengan $price';
  }

  @override
  String get paywallTrialCodeHint => 'Punya kode Omi Pro? Masukkan di layar berikutnya.';

  @override
  String get paywallTrialCancelNote => 'Batalkan kapan saja. Tanpa biaya, tanpa penalti.';

  @override
  String get paywallMonthlyFallbackTitle => 'Belum siap untuk setahun penuh?';

  @override
  String paywallMonthlyFallbackTrialBody(int days, String price) {
    return 'Mulai dengan paket bulanan saja. Gratis $days hari yang sama, lalu $price per bulan. Batalkan kapan saja.';
  }

  @override
  String get paywallMonthlyFallbackTrialCta => 'Coba bulanan gratis';

  @override
  String paywallTrialStarted(int days) {
    return 'Uji coba gratis $days hari Omi Pro Anda telah dimulai.';
  }

  @override
  String get paywallCancelAnytime => 'Batalkan kapan saja.';

  @override
  String get connectAnAgent => 'Hubungkan Agen';

  @override
  String syncCardSyncingAmount(String amount) {
    return 'Menyinkronkan $amount audio';
  }

  @override
  String get syncCardSyncingTitle => 'Menyinkronkan rekaman Anda';

  @override
  String syncStepDownloadingAmount(String done, String total) {
    return 'Mengunduh dari Omi Anda · $done dari $total';
  }

  @override
  String syncStepUploadingAmount(String done, String total) {
    return 'Mengunggah · $done dari $total';
  }

  @override
  String syncCardReadyAmount(String amount) {
    return '$amount siap disinkronkan';
  }

  @override
  String get syncDetailsTitle => 'Detail sinkronisasi';

  @override
  String get syncDetailsRightNow => 'Saat ini';

  @override
  String get syncDetailsYourOmi => 'Omi Anda';

  @override
  String get syncDetailsTransferSpeed => 'Kecepatan transfer';

  @override
  String get syncDetailsWaitingOnOmi => 'Menunggu Omi Anda';

  @override
  String get syncDetailsWaitingOnPhone => 'Menunggu ponsel ini';

  @override
  String get syncDetailsTranscribing => 'Sedang ditranskripsikan';

  @override
  String get syncDetailsAudioFiles => 'File audio';

  @override
  String get syncDetailsUploadedFilesAwaitingResults => 'File yang diunggah dan menunggu hasil';

  @override
  String get syncDetailsCopy => 'Salin detail untuk dukungan';

  @override
  String get chatAppsChannelPlanRequired => 'Tersedia di Omi Pro';

  @override
  String chatAppsAtCapacity(String app) {
    return '$app sudah penuh';
  }

  @override
  String get chatAppsJoinWaitlist => 'Gabung daftar tunggu';

  @override
  String get chatAppsOnWaitlist => 'Anda ada di daftar tunggu';

  @override
  String get chatAppsWaitlistJoined => 'Anda ada di daftar tunggu. Kami akan memberi tahu saat ada tempat.';

  @override
  String onboardingActCongratsTitle(String name) {
    return 'Semua siap, $name';
  }

  @override
  String get onboardingActDemoSummary =>
      'Makan siang dengan Sam, yang pindah ke Lisbon bulan Juni. Kamu mau kirim deck ke tim sebelum Jumat dan beli susu di jalan pulang.';

  @override
  String get onboardingActDemoTask1 => 'Kirim deck ke tim sebelum Jumat';

  @override
  String get onboardingActDemoTask2 => 'Beli susu di jalan pulang';

  @override
  String get onboardingActDemoTitle => 'Makan siang dengan Sam';

  @override
  String get onboardingActDictateBody => 'Katakan dengan gaya Anda. Omi urus sisanya.';

  @override
  String get onboardingActDictateBodyOmi => 'Bicara saja. Omi kamu sedang mendengarkan.';

  @override
  String get onboardingActDictateExample =>
      'Baru makan siang sama Sam, dia pindah ke Lisbon bulan Juni! Ingatkan aku kirim deck ke tim sebelum Jumat, dan beli susu di jalan pulang.';

  @override
  String get onboardingActDictateHint => 'Ketuk centang jika sudah selesai';

  @override
  String get onboardingActDictateTitle => 'Ceritakan hari Anda ke Omi';

  @override
  String get onboardingActIntro => 'Ayo coba Omi.';

  @override
  String get onboardingActJustNow => 'Baru saja';

  @override
  String get onboardingActMicAllow => 'Izinkan Mikrofon';

  @override
  String get onboardingActMicBody => 'Agar Omi bisa mendengar saat Anda bicara.';

  @override
  String get onboardingActMicFallbackBody => 'Omi kamu belum mengirim audio. Pakai ponselmu dulu.';

  @override
  String get onboardingActMicTitle => 'Omi butuh mikrofon Anda';

  @override
  String get onboardingActNoAudioOmi => 'Omi kamu tidak terdengar. Pastikan menyala dan dekat.';

  @override
  String get onboardingActNoAudioPhone => 'Suaramu belum terdengar. Coba bicara sedikit lebih keras.';

  @override
  String get onboardingActNotesLabel => 'Harimu, dirangkum';

  @override
  String get onboardingActPhoneMic => 'Mikrofon ponsel';

  @override
  String get onboardingActRateTitle => 'Suka Omi sejauh ini?';

  @override
  String get onboardingActRemembers => 'Omi mengingat, jadi kamu tidak perlu';

  @override
  String get onboardingActSavedToTasks => 'Disimpan ke tugasmu';

  @override
  String get onboardingActTasksLabel => 'Omi menangkap tugasmu';

  @override
  String get onboardingActWriting => 'Merangkum…';

  @override
  String get onboardingActYourWords => 'Ini yang Anda katakan';

  @override
  String get onboardingConnectOmi => 'Hubungkan Omi';

  @override
  String get onboardingConnectTapToConnect => 'Ketuk Omi kamu untuk menghubungkan.';

  @override
  String get waitingRoomTitle => 'Anda perlu Omi untuk memulai';

  @override
  String get waitingRoomBody =>
      'Ini liontin kecil yang Anda pakai. Omi mengubah percakapan Anda menjadi ringkasan dan tugas.';

  @override
  String get waitingRoomOrderedTitle => 'Omi Anda sedang dalam perjalanan';

  @override
  String get waitingRoomOrderedBody =>
      'Saat sudah tiba, kembali ke sini dan hubungkan. Hanya butuh sekitar satu menit.';

  @override
  String get waitingRoomArrived => 'Omi Saya Sudah Tiba';

  @override
  String get waitingRoomStepOrdered => 'Sudah dipesan';

  @override
  String get waitingRoomTrackOrder => 'Lacak Pesanan';

  @override
  String get waitingRoomTrackOrderDetail => 'Masuk dengan email yang Anda pakai untuk memesan';

  @override
  String get onboardingNoOmiYet => 'Belum punya Omi?';

  @override
  String get onboardingOmiNotOrdered => 'Belum memesan';

  @override
  String get onboardingOmiOrdered => 'Saya sudah memesannya';

  @override
  String get onboardingPermissionTapToFix => 'Ketuk untuk memperbaiki';

  @override
  String get onTheWayTitle => 'Dalam perjalanan';

  @override
  String get onTheWayAlmostReady => 'Hampir siap';

  @override
  String onTheWayRecordingCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count rekaman',
      one: '1 rekaman',
    );
    return '$_temp0';
  }

  @override
  String get activityEmpty => 'Belum ada aktivitas';

  @override
  String get activityNewSemantics => 'Aktivitas, item baru';

  @override
  String get activityLoadFailed => 'Tidak dapat memuat semua aktivitas Anda';

  @override
  String get activityNewItem => 'Baru';

  @override
  String get activityNeedsAttention => 'Perlu perhatian';

  @override
  String get activityRetryAll => 'Coba lagi semua';

  @override
  String get activityAttentionStorageUnknownTitle => 'Penyimpanan tidak dapat diperiksa';

  @override
  String get activityAttentionStorageSubtitle => 'Rekaman dijeda';

  @override
  String get activityAttentionUploadStalledTitle => 'Unggahan terhenti';

  @override
  String activityAttentionUploadRecordings(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count rekaman menunggu',
      one: '1 rekaman menunggu',
    );
    return '$_temp0';
  }

  @override
  String get attentionRerunNotes => 'Buat ulang catatan';

  @override
  String get attentionSummaryFailed => 'Percakapan ini tidak dapat diringkas';

  @override
  String get activityAttentionSemantics => 'Aktivitas, perlu perhatian';

  @override
  String connectAgentLastUsed(String time) {
    return 'Terakhir digunakan $time';
  }

  @override
  String get connectAgentDevelopers => 'Kunci MCP dan API untuk developer';

  @override
  String get connectAgentLoadFailed => 'Tidak dapat memuat koneksi Anda.';

  @override
  String get connectAgentActionFailed => 'Terjadi kesalahan. Coba lagi.';

  @override
  String get connectChatGptTitle => 'Hubungkan ChatGPT';

  @override
  String get connectChatGptStepApprove => 'Ketuk \"Hubungkan\", lalu masuk ke Omi';

  @override
  String get connectChatGptStepSend => 'Kirim pesan yang sudah kami ketikkan untuk Anda';

  @override
  String get openChatGpt => 'Buka ChatGPT';

  @override
  String get chatGptConnectedEverywhere => 'Terhubung di ponsel dan komputer';

  @override
  String get tryAskingChatGpt => 'Coba Tanyakan ke ChatGPT';

  @override
  String get tryAskingChatGptFooter => 'Ketuk salah satu untuk membuka ChatGPT dengan pertanyaan yang sudah terisi.';

  @override
  String get chatGptExampleMeetings => 'Apa saja yang saya sepakati di rapat kemarin?';

  @override
  String get chatGptExampleTasks => 'Ubah tugas Omi saya yang belum selesai menjadi rencana untuk minggu ini.';

  @override
  String get chatGptExampleGoals => 'Apa yang Omi ketahui tentang tujuan saya?';

  @override
  String get disconnectChatGpt => 'Putuskan ChatGPT';

  @override
  String get disconnectChatGptQuestion => 'Putuskan ChatGPT?';

  @override
  String get disconnectChatGptMessage =>
      'ChatGPT tidak akan bisa lagi membaca kenangan, percakapan, atau tugas Omi Anda.';

  @override
  String connectAgentNamed(String name) {
    return 'Hubungkan $name';
  }

  @override
  String connectAgentKeyCreated(String name) {
    return 'Kunci “$name” dibuat';
  }

  @override
  String get connectAgentPrepareFailed => 'Tidak dapat membuat kunci. Periksa koneksi Anda dan coba lagi.';

  @override
  String get copyPrompt => 'Salin Prompt';

  @override
  String revokeAgentKeyQuestion(String name) {
    return 'Cabut Kunci $name?';
  }

  @override
  String revokeAgentKeyMessage(String name) {
    return '$name langsung kehilangan akses ke memori Omi Anda.';
  }

  @override
  String get reconnect => 'Hubungkan ulang';

  @override
  String get chatGptNeedsReconnect => 'Perlu akses tambahan. Hubungkan ulang untuk memperbaiki.';

  @override
  String get summaryNotSummarizedYet => 'Belum diringkas';

  @override
  String get summaryEmptyStateBody =>
      'Omi dapat mengubah percakapan ini menjadi ringkasan umum, poin penting, dan tindakan.';

  @override
  String get summaryWithOmi => 'Ringkas dengan Omi';

  @override
  String summaryWithTemplate(String name) {
    return 'Ringkas dengan $name';
  }

  @override
  String get summaryUseDifferentTemplate => 'Gunakan template lain';

  @override
  String get summaryFromTheTranscript => 'Dari transkrip';

  @override
  String get summaryReadFullTranscript => 'Baca transkrip lengkap';

  @override
  String get summarySheetTitle => 'Ringkas dengan';

  @override
  String get summaryOmiTemplateSubtitle => 'Ringkasan umum, poin penting, dan tindakan';

  @override
  String get summaryYourTemplates => 'Template Anda';

  @override
  String get summarySuggestedTemplates => 'Disarankan untuk percakapan ini';

  @override
  String get summaryBrowseTemplates => 'Jelajahi template';

  @override
  String get summaryCreateYourOwn => 'Buat sendiri';

  @override
  String get summaryUseForNewConversations => 'Jadikan default saya';

  @override
  String get summaryTemplatesLoadFailed => 'Tidak dapat memuat template Anda. Omi tetap berfungsi.';

  @override
  String get summaryNoTemplatesYet => 'Anda belum menambahkan template. Jelajahi beberapa atau buat sendiri.';

  @override
  String summarySummarizingWith(String name) {
    return 'Meringkas dengan $name…';
  }

  @override
  String summaryTemplateFailedTitle(String name) {
    return '$name tidak dapat menyelesaikan';
  }

  @override
  String get summaryTemplateFailedBody => 'Template tidak menghasilkan ringkasan untuk percakapan ini.';

  @override
  String get summaryWithOmiInstead => 'Ringkas dengan Omi saja';

  @override
  String get summaryBusyTitle => 'Masih diproses';

  @override
  String get summaryBusyBody => 'Omi sedang memproses percakapan ini. Ringkasan akan muncul di sini setelah selesai.';

  @override
  String get summaryTranscriptionPendingTitle => 'Belum ditranskripsi';

  @override
  String get summaryTranscriptionPendingBody => 'Ringkasan akan muncul setelah transkrip siap.';

  @override
  String get summaryCheckAgain => 'Periksa lagi';

  @override
  String get summaryLimitTitle => 'Batas ringkasan tercapai';

  @override
  String get summaryLimitBody =>
      'Anda telah membuat ulang beberapa ringkasan dalam satu jam terakhir. Coba lagi nanti.';

  @override
  String get summaryFailedTitle => 'Tidak dapat meringkas';

  @override
  String get summaryProviderQuota => 'Isi saldo akun penyedia AI Anda atau periksa kuotanya.';

  @override
  String get summaryProviderRateLimit => 'Penyedia AI Anda membatasi frekuensi permintaan. Coba lagi nanti.';

  @override
  String get summaryProviderInvalidKey => 'Perbarui kunci API penyedia AI Anda di Pengaturan.';

  @override
  String get summaryFailedBody => 'Terjadi kesalahan saat meringkas percakapan ini.';

  @override
  String get noContentToDisplay => 'Tidak ada konten untuk ditampilkan';

  @override
  String get processingTakingLonger => 'Masih diproses — ini memakan waktu lebih lama dari biasanya.';

  @override
  String get onDeviceAtCapTitle => 'Anda telah mencapai batas bulan ini';

  @override
  String get onDeviceAtCapBody => 'Omi masih merekam. Pilih cara mentranskripsi sisa bulan ini.';

  @override
  String onDeviceLiveHoursReturn(String date) {
    return 'Penggunaan Anda direset pada $date.';
  }

  @override
  String get onDeviceTranscribeOnPhone => 'Transkripsi di ponsel ini';

  @override
  String get onDeviceIncluded => 'Termasuk';

  @override
  String get onDeviceOptionChargingBody => 'Berjalan saat ponsel mengisi daya.';

  @override
  String get onDeviceUpgradeBody => 'Upgrade ke Omi Pro untuk pemisahan pembicara dan akurasi lebih tinggi';

  @override
  String get onDeviceAtCapFooter => 'Tidak ada yang hilang. Anda dapat mengubahnya di Pengaturan › Transkripsi.';

  @override
  String onDeviceStepOf(int step, int total) {
    return 'Langkah $step dari $total';
  }

  @override
  String get onDeviceSetupBody =>
      'Omi mengunduh model ucapan sekali. Setelah itu, rekaman Anda diubah menjadi teks di sini, tanpa dihitung ke dalam penggunaan Anda.';

  @override
  String get onDeviceSpeechModel => 'Model suara';

  @override
  String onDeviceMegabytes(String size) {
    return '$size MB';
  }

  @override
  String onDeviceDownloadingWifi(int percent) {
    return 'Mengunduh lewat Wi-Fi · $percent%';
  }

  @override
  String onDeviceDownloadingPercent(int percent) {
    return 'Mengunduh · $percent%';
  }

  @override
  String onDeviceTimeLeft(String time) {
    return 'Sekitar $time lagi';
  }

  @override
  String get onDeviceWaitingForWifi => 'Menunggu Wi-Fi';

  @override
  String get onDeviceDownloadFailed => 'Unduhan tidak selesai';

  @override
  String get onDeviceModelNotDownloaded => 'Belum diunduh';

  @override
  String onDeviceModelInstalled(String size) {
    return 'Terpasang · $size';
  }

  @override
  String get onDeviceModelUnsupported => 'Belum tersedia di ponsel ini';

  @override
  String get onDeviceSetupKeepRecording => 'Tetap merekam selama pengunduhan. Tidak ada yang perlu menunggu.';

  @override
  String get onDeviceSetupAudioStays => 'Audio tetap di ponsel Anda sampai ditranskripsi.';

  @override
  String get onDeviceWifiOnly => 'Unduh hanya lewat Wi-Fi';

  @override
  String get onDeviceDownloadModel => 'Unduh Model Suara';

  @override
  String get onDeviceScheduleTitle => 'Waktu Transkripsi';

  @override
  String get onDeviceScheduleHeadline => 'Kapan Omi sebaiknya mentranskripsi?';

  @override
  String get onDeviceScheduleBody => 'Anda dapat mengubahnya kapan saja.';

  @override
  String get onDeviceScheduleCharging => 'Saat mengisi daya';

  @override
  String get onDeviceScheduleChargingBody => 'Transkrip muncul setelah Anda mengisi daya, biasanya semalaman.';

  @override
  String get onDeviceBatteryAlmostNone => 'Baterai: hampir tidak ada';

  @override
  String get onDeviceScheduleHours => 'Setiap beberapa jam';

  @override
  String get onDeviceScheduleHoursBody =>
      'Menyusul dalam sesi singkat saat memakai baterai, jadi transkrip jarang tertinggal lebih dari beberapa jam.';

  @override
  String onDeviceBatteryPerDay(int percent) {
    return 'Baterai: sekitar $percent% per hari';
  }

  @override
  String get onDeviceScheduleLive => 'Saat Anda berbicara';

  @override
  String get onDeviceScheduleLiveBody => 'Mentranskripsikan secara berkala saat Omi terbuka.';

  @override
  String onDeviceBatteryPerHour(int percent) {
    return 'Baterai: sekitar $percent% per jam percakapan';
  }

  @override
  String onDeviceQueueWaiting(String duration) {
    return '$duration menunggu ditranskripsi';
  }

  @override
  String get onDeviceQueueChargingBody =>
      'Akan siap setelah Anda mengisi daya ponsel. Perekaman berlanjut seperti biasa.';

  @override
  String get onDeviceQueueHoursBody => 'Omi menyusul setiap beberapa jam. Perekaman berlanjut seperti biasa.';

  @override
  String get onDeviceQueueLowBatteryBody =>
      'Menunggu pengisi daya karena baterai lemah. Perekaman berlanjut seperti biasa.';

  @override
  String get onDeviceTranscribeNow => 'Transkripsi Sekarang';

  @override
  String get onDeviceUsesBattery => 'Memakai baterai';

  @override
  String get onDeviceTranscribing => 'Mentranskripsi…';

  @override
  String get onDeviceWaitingForCharger => 'Menunggu pengisi daya';

  @override
  String get onDeviceWaitingToTranscribe => 'Menunggu ditranskripsi';

  @override
  String get onDeviceWaitingForSetup => 'Tersimpan, menunggu penyiapan';

  @override
  String get onDeviceTranscribedOnIphone => 'Ditranskripsi di iPhone ini';

  @override
  String get onDeviceTranscribedOnPhone => 'Ditranskripsi di ponsel ini';

  @override
  String get onDeviceTranscribedSummarizedOnIphone => 'Ditranskripsi dan diringkas di iPhone ini';

  @override
  String get onDeviceSummarizedByCloud => 'Diringkas oleh Omi Cloud';

  @override
  String get onDeviceWhyPhoneTitle => 'Mengapa ini dilakukan di ponsel Anda';

  @override
  String get onDeviceWhyLiveHoursUsed => 'Anda mencapai batas bulan ini, jadi Omi mentranskripsinya di ponsel Anda.';

  @override
  String get onDeviceWhySavingLiveHours => 'Anda memilih transkripsi di ponsel ini untuk menghemat penggunaan.';

  @override
  String get onDeviceWhySummaryOnPhone => 'Ringkasan juga dibuat di iPhone ini.';

  @override
  String get onDeviceWhyNoSummary =>
      'Tidak ada ringkasan karena ringkasan untuk transkrip yang dibuat di perangkat dinonaktifkan.';

  @override
  String get onDeviceWhyCloudTitle => 'Mengapa Omi Cloud membuat ringkasan ini';

  @override
  String get onDeviceWhyCloudIphone =>
      'iPhone ini tidak dapat meringkas sendiri (perlu iPhone 15 Pro atau yang lebih baru). Transkrip dibuat di ponsel Anda, dan hanya teksnya yang dikirim ke Omi untuk diringkas. Ini tidak dihitung ke dalam penggunaan Anda.';

  @override
  String get onDeviceWhyCloudPhone =>
      'Ponsel ini tidak dapat meringkas sendiri. Transkrip dibuat di ponsel Anda, dan hanya teksnya yang dikirim ke Omi untuk diringkas. Ini tidak dihitung ke dalam penggunaan Anda.';

  @override
  String get onDeviceRedoWithCloud => 'Ulangi dengan Omi Cloud';

  @override
  String get onDeviceRedoHint => 'Upgrade ke Omi Pro untuk pemisahan pembicara dan akurasi lebih tinggi';

  @override
  String get onDeviceKeepEverything => 'Lewati ringkasan untuk transkrip yang dibuat di perangkat';

  @override
  String get onDeviceKeepEverythingSubtitle =>
      'Transkrip yang dibuat di perangkat tidak diringkas otomatis. Omi masih dapat menerima audio dari transkripsi langsung dan sinkronisasi cloud, serta teks saat Anda mengobrol, mengedit, atau menonaktifkan pengaturan ini.';

  @override
  String get onDeviceAfterLiveHours => 'Saat Anda mencapai batas';

  @override
  String get onDeviceWhen => 'Kapan';

  @override
  String get onDeviceSummaries => 'Ringkasan';

  @override
  String get onDeviceSummariesOnIphone => 'Di iPhone ini';

  @override
  String get onDeviceSummariesCloud => 'Oleh Omi Cloud';

  @override
  String get onDeviceSaveLiveHours => 'Selalu transkripsi di ponsel ini';

  @override
  String get onDeviceSaveLiveHoursSubtitle => 'Menghemat penggunaan Anda. Tanpa label pembicara.';

  @override
  String get onDeviceOnThisPhone => 'Di ponsel ini';

  @override
  String get onDeviceAudioWaiting => 'Audio menunggu di ponsel';

  @override
  String get onDeviceRemoveModel => 'Hapus Model Suara';

  @override
  String get onDeviceRemoveModelTitle => 'Hapus model suara?';

  @override
  String get onDeviceRemoveModelMessage =>
      'Rekaman akan menunggu di ponsel ini sampai Anda mengunduhnya lagi atau penggunaan Anda direset.';

  @override
  String get onDeviceRemove => 'Hapus';

  @override
  String get onDeviceFinishSetupTitle => 'Selesaikan penyiapan untuk melihat transkrip';

  @override
  String get onDeviceFinishSetupBody =>
      'Anda telah mencapai batas bulan ini. Omi masih merekam dan menyimpan audio di ponsel Anda. Unduh model ucapan dan ia akan menyusul.';

  @override
  String onDeviceDownloadSize(String size) {
    return 'Unduhan $size';
  }

  @override
  String get onDeviceUnsupportedBody =>
      'Ponsel ini belum dapat menjalankan model ucapan. Audio tetap tersimpan sampai penggunaan Anda direset atau Anda meningkatkan paket.';

  @override
  String get onDeviceEntrySubtitle => 'Saat Anda mencapai batas, transkripsi di ponsel ini';

  @override
  String onDeviceMeterLineShort(int percent, String reset) {
    return '$percent% terpakai · $reset';
  }

  @override
  String onDeviceMeterLineHours(int percent, int hours, String reset) {
    return '$percent% terpakai · sekitar $hours jam rekaman tersisa · $reset';
  }

  @override
  String get onDeviceGetMoreUsage => 'Dapatkan lebih banyak penggunaan';

  @override
  String onDeviceGettingSpeechReady(int percent) {
    return 'Menyiapkan ucapan · $percent%';
  }

  @override
  String heldAudioRecordingTitle(String time) {
    return 'Rekaman, $time';
  }

  @override
  String heldAudioRecordingSubtitle(String duration) {
    return '$duration · Menunggu transkripsi';
  }

  @override
  String get heldAudioLiveTitle => 'Transkripsi cloud dijeda';

  @override
  String get heldAudioLiveBody => 'Anda mencapai batas bulan ini. Omi tetap merekam.';

  @override
  String heldAudioRecordedSinceLimit(int minutes) {
    return '$minutes mnt terekam sejak batas';
  }

  @override
  String heldAudioWaiting(String duration) {
    return '$duration menunggu';
  }

  @override
  String heldAudioCardTitle(String duration) {
    return '$duration menunggu ditranskripsi';
  }

  @override
  String heldAudioAndMore(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'dan $count lainnya',
      one: 'dan 1 lainnya',
    );
    return '$_temp0';
  }

  @override
  String get heldAudioRecovering => 'Mentranskripsikan rekaman Anda yang menunggu';

  @override
  String get processingPaused => 'Pemrosesan dijeda. Anda telah mencapai batas bulan ini.';

  @override
  String get processingStored => 'Rekaman Anda disimpan untuk nanti.';

  @override
  String processingEstimate(String duration, String percent) {
    return '$duration, $percent% dari waktu bulan ini.';
  }

  @override
  String get processingNewestFirst =>
      'Kami akan memproses rekaman terbaru terlebih dahulu sesuai sisa jatah. Sisanya akan tetap menunggu.';

  @override
  String get processingProgress => 'Memproses rekaman Anda yang menunggu…';

  @override
  String get waitingForTranscriptionAllowance => 'Menunggu kuota transkripsi tersedia';

  @override
  String get processingDeferred => 'Menunggu pemrosesan';

  @override
  String processingCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count percakapan menunggu',
      one: '1 percakapan menunggu',
    );
    return '$_temp0';
  }

  @override
  String playbackPartialAudioSaved(String saved, String total) {
    return '$saved dari $total audio tersimpan';
  }

  @override
  String get activityAttentionLinkStalledSubtitle => 'Omi masih merekam';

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
      other: '$count momen',
      one: '1 momen',
    );
    return '$_temp0';
  }

  @override
  String get episodeMoments => 'Momen';

  @override
  String get episodeFollowUps => 'Tindak lanjut';

  @override
  String get episodeOpenTranscript => 'Buka transkrip';

  @override
  String get episodeSoFar => 'Sejauh ini';

  @override
  String get episodeUpdatedJustNow => 'Baru diperbarui · catatan lengkap saat selesai';

  @override
  String episodeUpdatedMinutesAgo(int minutes) {
    return 'Diperbarui $minutes mnt lalu · catatan lengkap saat selesai';
  }

  @override
  String get episodeNotesUnavailable => 'Catatan langsung tidak diperbarui. Lihat transkrip untuk sementara.';

  @override
  String episodeCaptureFor(String duration) {
    return 'Merekam · $duration';
  }

  @override
  String get episodePrevious => 'Episode sebelumnya';

  @override
  String captureChunksPending(int pending) {
    return 'Bagian tertunda: $pending';
  }

  @override
  String get episodeNotesSoon => 'Catatan muncul setelah beberapa menit pertama percakapan.';

  @override
  String get episodeWrapUpNow => 'Selesaikan Sekarang';

  @override
  String get episodeWrapsUpHint => 'Omi menyelesaikannya saat Anda beralih';

  @override
  String episodeTaskCaptured(String text) {
    return 'Tugas tertangkap: $text';
  }

  @override
  String episodeReminderCaptured(String text) {
    return 'Pengingat tertangkap: $text';
  }

  @override
  String episodeTaskSaved(String text) {
    return 'Tugas disimpan: $text';
  }

  @override
  String episodeAddingFromOmi(String duration) {
    return 'menambahkan $duration dari Omi Anda';
  }

  @override
  String get episodeListeningNow => 'Sedang mendengarkan';

  @override
  String get deviceHeardToday => 'Didengar hari ini';

  @override
  String get deviceToSync => 'belum disinkronkan';

  @override
  String get deviceRightNow => 'Saat ini';

  @override
  String deviceLiveEpisode(String duration) {
    return 'Episode langsung · $duration';
  }

  @override
  String get deviceCatchingUp => 'Mengejar ketinggalan';

  @override
  String deviceCatchingUpProgress(int done, int total) {
    return '$done dari $total mnt';
  }

  @override
  String get deviceControls => 'Kontrol';

  @override
  String homeBackgroundLine(String items) {
    return 'Juga: $items';
  }

  @override
  String get deviceOnboardingPressButtonTitle => 'Tekan tombol di Omi kamu';

  @override
  String get deviceOnboardingPressButtonSubtitle => 'Satu tekanan singkat. Lalu tanyakan apa saja.';

  @override
  String get deviceOnboardingAskNowTitle => 'Ajukan pertanyaanmu';

  @override
  String get deviceOnboardingAskNowSubtitle => 'Ucapkan dengan lantang. Omi mendengarkan.';

  @override
  String get deviceOnboardingPressAgainHint => 'Selesai? Tekan tombol lagi untuk mengirim.';

  @override
  String trialUpsellTitle(int days) {
    return 'Coba Omi Pro gratis selama $days hari';
  }

  @override
  String get trialUpsellCardNote => 'Tambahkan kartu untuk mulai. Hari ini kamu tidak membayar apa pun.';

  @override
  String trialUpsellRenewalTerms(int days) {
    return 'Setelah $days hari, paket berbayar dimulai dengan harga di bawah, kecuali kamu batalkan sebelumnya. Batalkan di Pengaturan > Paket & Penggunaan.';
  }

  @override
  String trialUpsellClaim(int days) {
    return 'Ambil uji coba $days hari';
  }

  @override
  String settingsUpgradeTrialSubtitle(int days) {
    return 'Mulai uji coba gratis $days hari';
  }

  @override
  String get pairingPowerOnTitle => 'Nyalakan Omi Anda';

  @override
  String get pairingPowerOnSubtitle => 'Tekan tombol sekali dan dekatkan ke ponsel.';

  @override
  String get walkthroughBackgroundRecordingNote => 'Selesai. Omi akan terus merekam percakapanmu di latar belakang.';

  @override
  String get noThanks => 'Tidak, terima kasih';

  @override
  String get recapInTheBackground => 'Di latar belakang';

  @override
  String retentionOfferAccept(int percent) {
    return 'Tetap dengan diskon $percent%';
  }

  @override
  String retentionOfferBody(String price, int months) {
    return 'Tetap dan bayar $price per bulan selama $months bulan ke depan.';
  }

  @override
  String retentionOfferApplied(int percent, int months) {
    return 'Selesai. Diskon $percent% untuk $months bulan ke depan.';
  }

  @override
  String get othersSpeakerLabel => 'Lainnya';

  @override
  String get livePreviewListening => 'Listening… words appear here as you speak.';

  @override
  String get livePreviewStarting => 'Starting live preview…';

  @override
  String get openLoopAnswerDone => 'Selesai';

  @override
  String get openLoopAnswerRemind => 'Ingatkan saya nanti';

  @override
  String get openLoopAnswerDrop => 'Abaikan';

  @override
  String get syncRejectionInvalidDate => 'Tanggal perekaman tidak valid';

  @override
  String get syncDeleteKeptUploading => 'Beberapa bagian masih diunggah dan tetap disimpan';

  @override
  String get syncRejectionServer => 'Ditolak oleh server';

  @override
  String get syncRejectionTooLarge => 'Terlalu besar';

  @override
  String get syncCardUploadsPaused => 'Unggahan dijeda sejenak. Akan dilanjutkan otomatis.';

  @override
  String episodeContinues(Object title) {
    return 'Melanjutkan “$title”';
  }

  @override
  String episodeLiveSince(Object time) {
    return '· sejak $time';
  }

  @override
  String get episodeNotesStartWithTranscript => 'Catatan dimulai saat transkrip final tiba.';

  @override
  String livePreviewBehind(Object duration) {
    return 'Transkrip final tertunda sekitar $duration';
  }

  @override
  String get livePreviewCatchingUp => 'Transkrip final sedang menyusul';

  @override
  String get livePreviewNoEngineBody => 'Kata-katamu muncul di sini satu hingga dua menit setelah kamu mengucapkannya.';

  @override
  String get livePreviewOnPhoneDivider => 'Baru saja, di ponsel ini';

  @override
  String get livePreviewTurnOnLiveText => 'Aktifkan teks langsung';

  @override
  String get onTheWayUploadsByItself => 'Mengunggah sendiri. Percakapan terisi seiring datangnya.';

  @override
  String get onTheWayUploadsWhenOnline =>
      'Mengunggah sendiri setelah Anda kembali online. Percakapan terisi seiring datangnya.';

  @override
  String get onTheWayDayUploading => 'Mengunggah';

  @override
  String get onTheWayDayNext => 'Berikutnya';

  @override
  String get onTheWayDayQueued => 'Dalam antrean';

  @override
  String get onTheWayNoDate => 'Tanpa tanggal';

  @override
  String get onTheWayFootnote =>
      'Rekaman yang gagal terus dicoba ulang di latar belakang. Apa pun yang tidak bisa kami transkripsikan akan otomatis dilaporkan ke kami.';

  @override
  String deleteLocalRecordingsWarning(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          '$count rekaman belum diunggah. Jika dihapus sekarang, rekaman ini akan hilang — biarkan aplikasi tetap terbuka hingga pengunggahan selesai.',
      one:
          '1 rekaman belum diunggah. Jika dihapus sekarang, rekaman ini akan hilang — biarkan aplikasi tetap terbuka hingga pengunggahan selesai.',
    );
    return '$_temp0';
  }

  @override
  String get deleteConfirmGraceSubtitle => 'Tinjau dampaknya pada data Anda sebelum pergi.';

  @override
  String get deletePauseConfirmation => 'Omi dijeda. Lanjutkan perekaman kapan saja.';

  @override
  String deleteProcessingKept(int count, int days) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count rekaman masih diproses. Rekaman tersebut akan disimpan di akun Anda selama ',
      one: '1 rekaman masih diproses. Rekaman ini akan disimpan di akun Anda selama ',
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
      other: 'Kenangan dan percakapan Anda akan dihapus setelah $days hari.',
      one: 'Kenangan dan percakapan Anda akan dihapus setelah 1 hari.',
    );
    return '$_temp0';
  }

  @override
  String get deleteAppsDisconnectImmediately => 'Aplikasi dan integrasi Anda akan langsung terputus.';

  @override
  String get deleteSubscriptionImmediately => 'Langganan Anda langsung dibatalkan.';

  @override
  String get deleteRestoreTitle => 'Akun Anda menunggu penghapusan';

  @override
  String get deleteRestoreSubtitle => 'Berubah pikiran? Pulihkan akun Anda sebelum dihapus.';

  @override
  String get deleteRestoreKeepData => 'Pulihkan kenangan dan percakapan Anda.';

  @override
  String get deleteRestoreBillingNotice =>
      'Langganan Anda tetap dibatalkan. Hubungkan kembali aplikasi dan integrasi setelah memulihkan akun.';

  @override
  String deleteRestoreDaysRemaining(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'Anda memiliki $days hari lagi untuk memulihkan akun Anda.',
      one: 'Anda memiliki 1 hari lagi untuk memulihkan akun Anda.',
    );
    return '$_temp0';
  }

  @override
  String get deleteRestoreButton => 'Pulihkan akun saya';

  @override
  String get deleteFinishButton => 'Selesaikan penghapusan';

  @override
  String get deleteFinishNowButton => 'Hapus akun saya sekarang';

  @override
  String get deleteFinishNowWarning =>
      'Ini akan mengakhiri masa pemulihan. Akun dan rekaman Anda akan dihapus secara permanen.';

  @override
  String get deleteRestoreLessThanDayRemaining =>
      'Anda memiliki waktu kurang dari satu hari untuk memulihkan akun Anda.';

  @override
  String get deleteFinishNowTitle => 'Hapus Akun Anda?';

  @override
  String get syncHealthAlerts => 'Peringatan kesehatan sinkronisasi';

  @override
  String get syncHealthAlertsDescription =>
      'Beri tahu saya jika Omi tidak menyinkronkan rekaman selama lebih dari sehari';

  @override
  String get syncStallAlertTitle => 'Omi tidak tersinkronisasi';

  @override
  String syncStallAlertBody(int hours) {
    return 'Tidak ada rekaman dari Omi Anda yang tersinkronisasi selama lebih dari $hours jam. Buka Omi untuk memeriksa koneksi perangkat Anda.';
  }

  @override
  String get activityAttentionSyncStalledTitle => 'Omi tidak tersinkronisasi';

  @override
  String activityAttentionSyncStalledSubtitle(int hours) {
    return 'Tidak ada rekaman yang tersinkronisasi selama lebih dari $hours jam';
  }

  @override
  String get yearlySwitchTitle => 'Beralih ke Tahunan';

  @override
  String yearlySwitchRowSavings(String amount) {
    return 'Hemat $amount per tahun';
  }

  @override
  String yearlySwitchHomeTitle(String amount) {
    return 'Hemat $amount per tahun dengan bayar tahunan';
  }

  @override
  String yearlySwitchFirstYearHeadline(String monthly) {
    return 'Tahunan: $monthly/bln di tahun pertama';
  }

  @override
  String yearlySwitchFirstYearBilled(String price, String yearly) {
    return 'Ditagih tahunan: $price untuk tahun pertama, lalu $yearly per tahun';
  }

  @override
  String get yearlySwitchHomeSubtitle => 'Paket yang sama, dibayar setahun sekali';

  @override
  String get yearlySwitchPlanLabel => 'Paket';

  @override
  String yearlySwitchPlanValue(String plan, String price) {
    return '$plan, $price per tahun';
  }

  @override
  String get yearlySwitchFirstYearLabel => 'Tahun pertama';

  @override
  String yearlySwitchFirstYearValue(String monthly, String price) {
    return '$monthly/bln, $price per tahun';
  }

  @override
  String get yearlySwitchDueToday => 'Dibayar hari ini';

  @override
  String get yearlySwitchRenews => 'Diperpanjang';

  @override
  String yearlySwitchRenewsAt(String date, String price) {
    return '$date seharga $price';
  }

  @override
  String get yearlySwitchCreditNote => 'Termasuk kredit untuk sisa bulan ini.';

  @override
  String get yearlySwitchDeclined => 'Pembayaran ditolak. Anda tetap bayar bulanan.';

  @override
  String get yearlySwitchFailed => 'Tidak dapat beralih. Anda tetap bayar bulanan.';

  @override
  String get yearlySwitchPreviewFailed => 'Tidak dapat memuat harga Anda.';

  @override
  String get yearlySwitchUnavailable => 'Pembayaran tahunan belum tersedia untuk paket Anda saat ini.';

  @override
  String get yearlySwitchDoneTitle => 'Anda sekarang bayar tahunan';

  @override
  String yearlySwitchDoneBody(String amount, String date) {
    return '$amount ditagih hari ini. Diperpanjang $date.';
  }

  @override
  String chatAppsWaitingMessageIn(String app) {
    return 'Kirim pesan di $app. Layar ini akan diperbarui segera setelah Omi menerimanya.';
  }

  @override
  String chatAppsCodeExpiredMessageIn(String app) {
    return 'Dapatkan kode baru lalu kirim dari $app.';
  }

  @override
  String get episodeWritingNotes => 'Menulis catatan…';

  @override
  String get homeStepTranscribing => 'Sedang mentranskrip…';

  @override
  String get episodeWritingNotesDetail => 'Menyelesaikan transkrip dulu. Anda boleh meninggalkan halaman ini.';

  @override
  String episodeCoversUpTo(Object time) {
    return 'Mencakup hingga $time · catatan lengkap saat selesai';
  }

  @override
  String liveTranscribedUpTo(Object time) {
    return 'Ditranskripsi hingga $time';
  }

  @override
  String liveAudioSaved(Object duration) {
    return '$duration tersimpan';
  }

  @override
  String get liveAudioSavedDetail => 'Pembicara dan transkrip akhir akan muncul di sini saat diunggah.';

  @override
  String get searchNoiseFilter => 'Klip pendek';

  @override
  String reviewChangeConversationCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count percakapan',
      one: '1 percakapan',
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
    return 'Tampilkan semua $count';
  }

  @override
  String get reviewChangeSeeEvidence => 'Lihat bukti';

  @override
  String get reviewChangeViewTask => 'Lihat tugas';

  @override
  String get dreamReportShadowBanner =>
      'Mode pratinjau: Dream menunjukkan apa yang akan diubah, tetapi belum ada yang berubah di akunmu.';

  @override
  String dreamReportStats(int records, int tokens) {
    return 'Membaca $records item · $tokens token';
  }

  @override
  String get dreamReportFeedback => 'Dilaporkan ke tim Omi';

  @override
  String dreamReportPasses(int count, int limit) {
    return '$count dari $limit putaran hari ini';
  }

  @override
  String dreamReportQueued(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count perubahan menunggu',
      one: '1 perubahan menunggu',
      zero: 'Tidak ada perubahan menunggu',
    );
    return '$_temp0';
  }

  @override
  String dreamReportDropped(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count perubahan lama dilewati',
      one: '1 perubahan lama dilewati',
    );
    return '$_temp0';
  }

  @override
  String dreamReportPrivacyHeld(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count laporan ditahan demi privasi',
      one: '1 laporan ditahan demi privasi',
    );
    return '$_temp0';
  }

  @override
  String get syncStepLabelDownload => 'Omi → ponsel';

  @override
  String get syncStepLabelUpload => 'Unggah';

  @override
  String get syncStepLabelTranscribe => 'Transkripsi';

  @override
  String get syncDetailsForSupport => 'Untuk dukungan';

  @override
  String get episodeOnDeviceNotesFootnote =>
      'Disusun di ponselmu sementara kamu bicara. Catatan lengkap tiba bersama transkrip final.';

  @override
  String get episodeOnThisPhone => 'Di ponsel ini';

  @override
  String get livePreviewNoEngineTitle => 'Merekam dengan aman';

  @override
  String get onTheWayDetailsForSupport => 'Detail untuk dukungan';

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
  String get homeNoiseFoldShow => 'Tampilkan';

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
  String get speakerWholeRecording => 'Terapkan ke seluruh rekaman';

  @override
  String get speakerSelectionChanged => 'Pembicara berubah. Pilih baris lagi.';

  @override
  String speakerRenameIssue(String reason) {
    String _temp0 = intl.Intl.selectLogic(
      reason,
      {
        'limit': 'Rekaman terlalu besar. Pilih lebih sedikit baris dalam satu percakapan.',
        'partial': 'Beberapa baris tersimpan. Pilih baris yang tersisa dan coba lagi.',
        'other': 'Beberapa baris tersimpan. Pilih baris yang tersisa dan coba lagi.',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerRecordingCoverage(String state, int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Mengganti nama $count baris hanya di percakapan yang tersedia.',
      one: 'Mengganti nama 1 baris hanya di percakapan yang tersedia.',
    );
    String _temp1 = intl.Intl.selectLogic(
      state,
      {
        'scope': 'Baris lain dari suara ini (cakupan rekaman belum dipastikan)',
        'other': '$_temp0',
      },
    );
    return '$_temp1';
  }

  @override
  String get episodeFinishingUp => 'Menyelesaikan…';

  @override
  String get buildAndShareApp => 'Bangun dan bagikan aplikasi kustom Anda';

  @override
  String get membersAndCounting => '8000+ anggota dan terus bertambah.';

  @override
  String get privacyIntro =>
      'Di Omi, kami berkomitmen untuk melindungi privasi Anda. Halaman ini memungkinkan Anda mengontrol bagaimana data Anda disimpan dan digunakan.';

  @override
  String get dataProtectionDesc =>
      'Data Anda diamankan secara default dengan enkripsi yang kuat. Tinjau pengaturan dan opsi privasi Anda di bawah ini.';

  @override
  String get transcriptionConfig => 'Konfigurasi penyedia STT';

  @override
  String get importDataConfig => 'Impor data dari sumber lain';

  @override
  String get understandingSubtitle => 'Kata-kata yang dipahami dari percakapan Anda.';

  @override
  String get rememberingSubtitle => 'Fakta dan detail yang diingat untuk Anda.';

  @override
  String get debugLogsDesc => 'Membantu mendiagnosis masalah';

  @override
  String get deleteKnowledgeGraphMessage =>
      'Ini akan menghapus semua data grafik pengetahuan turunan (simpul dan koneksi). Memori asli Anda akan tetap aman. Grafik akan dibangun kembali seiring waktu atau pada permintaan berikutnya.';

  @override
  String get deleteKnowledgeGraphDesc => 'Bersihkan semua simpul dan koneksi';

  @override
  String get enhanceTranscriptAccuracyDesc =>
      'Seiring model kami meningkat, kami dapat memberikan hasil transkripsi yang lebih baik untuk rekaman Anda.';

  @override
  String get bestInClassTranscription => 'Transkripsi terbaik di kelasnya tanpa pengaturan';

  @override
  String get optimizedForConversation => 'Dioptimalkan untuk percakapan';

  @override
  String get highAccuracy => 'Akurasi tinggi';

  @override
  String get privacyFirst => 'Privasi utama';

  @override
  String get keepGoing => 'Terus lanjutkan, Anda melakukannya dengan baik';

  @override
  String get personalGrowthJourney =>
      'Perjalanan pertumbuhan pribadi Anda dengan AI yang mendengarkan setiap kata Anda.';

  @override
  String get memoryAllowUse => 'Izinkan penggunaan';

  @override
  String get memoryDontUse => 'Jangan gunakan';

  @override
  String get alwaysInContext => 'Selalu dalam konteks';

  @override
  String get firmwareBatteryAbove15 => 'Baterai di atas 15%';

  @override
  String get configureSttProvider => 'Konfigurasikan penyedia STT';

  @override
  String get clearAllNodesAndConnections => 'Hapus semua node dan koneksi';

  @override
  String get welcomeToOmiDescription =>
      'Selamat datang di Omi! Pendamping AI Anda siap membantu Anda dengan percakapan, tugas, dan banyak lagi.';

  @override
  String get conversationsProcessedAutomatically => 'Percakapan diproses secara otomatis';

  @override
  String get getInsightsInstantly => 'Dapatkan wawasan dan ringkasan secara instan';

  @override
  String get dailyScoreDescription => 'Skor untuk membantu Anda\nlebih fokus pada eksekusi.';

  @override
  String get startConversation => 'Mulai percakapan dan biarkan keajaiban dimulai';

  @override
  String get wearableAiCompanion => 'Pendamping AI yang dapat dikenakan';

  @override
  String get organizeAndControlMemories => 'Atur dan kontrol memori Anda';

  @override
  String get setAllMemoriesToPrivate => 'Atur semua memori ke visibilitas privat';

  @override
  String get setAllMemoriesToPublic => 'Atur semua memori ke visibilitas publik';

  @override
  String get selectPreferredLanguageForBestExperience => 'Pilih bahasa pilihan Anda untuk pengalaman Omi terbaik';

  @override
  String get enableFeaturesForBestExperience => 'Aktifkan fitur untuk pengalaman Omi terbaik di perangkat Anda.';

  @override
  String get deliveryTimeDescription => 'Kapan menerima ringkasan harian Anda';

  @override
  String get configureSTTProvider => 'Konfigurasi penyedia STT';

  @override
  String get setConversationEndDescription => 'Atur kapan percakapan berakhir otomatis';

  @override
  String get clearNodesDescription => 'Hapus semua node dan koneksi';

  @override
  String get deleteKnowledgeGraphWarning =>
      'Ini akan menghapus semua data grafik pengetahuan turunan. Kenangan asli Anda tetap aman.';

  @override
  String get createAndShareYourApp => 'Buat dan bagikan aplikasi Anda';

  @override
  String get e2eeDescription =>
      'Enkripsi end-to-end adalah standar emas untuk privasi. Saat diaktifkan, data Anda dienkripsi di perangkat Anda sebelum dikirim ke server kami. Ini berarti tidak ada seorang pun, bahkan Omi, yang dapat mengakses konten Anda.';

  @override
  String get secureEncryptionDescription =>
      'Data Anda dienkripsi dengan kunci yang unik untuk Anda di server kami, yang dihosting di Google Cloud. Ini berarti konten mentah Anda tidak dapat diakses oleh siapa pun, termasuk staf Omi atau Google, langsung dari database.';

  @override
  String get e2eeCardDescription =>
      'Aktifkan untuk keamanan maksimum di mana hanya Anda yang dapat mengakses data Anda. Ketuk untuk mempelajari lebih lanjut.';

  @override
  String get yourOmiUnleashed => 'Omi Anda, dibebaskan. Pilih tak terbatas untuk kemungkinan tanpa akhir.';

  @override
  String get privacyIntroText =>
      'Di Omi, kami menganggap privasi Anda dengan sangat serius. Kami ingin transparan tentang data yang kami kumpulkan dan bagaimana kami menggunakannya. Inilah yang perlu Anda ketahui:';

  @override
  String get commitmentText =>
      'Kami berkomitmen untuk menggunakan data yang kami kumpulkan hanya untuk membuat Omi menjadi produk yang lebih baik untuk Anda. Privasi dan kepercayaan Anda sangat penting bagi kami.';

  @override
  String get thankYouText =>
      'Terima kasih telah menjadi pengguna Omi yang berharga. Jika Anda memiliki pertanyaan atau kekhawatiran, jangan ragu untuk menghubungi kami di team@basedhardware.com.';

  @override
  String get knowledgeGraphDeleteDescription =>
      'Ini akan menghapus semua data grafik pengetahuan turunan (node dan koneksi). Memori asli Anda akan tetap aman. Grafik akan dibangun kembali seiring waktu atau pada permintaan berikutnya.';

  @override
  String get howPeopleWorks =>
      'Setelah seseorang dibuat, Anda dapat pergi ke transkrip percakapan dan menetapkan segmen yang sesuai, dengan cara itu Omi akan dapat mengenali ucapan mereka juga!';

  @override
  String get buildAndShareYourCustomApp => 'Buat dan bagikan aplikasi kustom Anda';

  @override
  String get onboardingChooseYourPreference => 'Pilih preferensi Anda';

  @override
  String get onboardingGrantRequiredAccess => 'Berikan akses yang diperlukan';

  @override
  String get apiEnvironmentDescription => 'Pilih server yang akan dihubungkan';

  @override
  String get phoneCallsUpsellFeature4 => 'Panggilan Anda tetap pribadi dan aman';

  @override
  String get omisStorageDesc =>
      'Saat Omi tidak terhubung ke ponsel Anda, ia menyimpan audio secara lokal di memori bawaannya. Anda tidak akan pernah kehilangan rekaman.';

  @override
  String get permissionsSetupDescription => 'Aktifkan beberapa izin agar Omi dapat bekerja dengan maksimal.';

  @override
  String get architectSubtitle => 'AI canggih — ribuan chat + otomatisasi agen';

  @override
  String syncCardProgressOf(int current, int total) {
    return '$current dari $total';
  }

  @override
  String get newestFirst => 'Terbaru lebih dulu';

  @override
  String get backgroundModeNote => 'Untuk saat ini hanya berfungsi dengan perangkat Omi dan terus ditingkatkan.';

  @override
  String conversationsNotCapturedCount(int count) {
    return 'Tidak direkam ($count)';
  }

  @override
  String get speakerTagPromptSubtitle => 'Pemeriksaan singkat suara dari dua hari terakhir';

  @override
  String transcriptionsPendingCount(int count) {
    return 'Transkripsi tertunda $count';
  }

  @override
  String get captureRecoveryBanner => 'Omi tidak mengirim audio — ketuk untuk menghubungkan kembali';

  @override
  String get capturePendantDisconnectedDetail =>
      'Liontin kehilangan koneksi dengan ponsel ini. Omi akan menyambung kembali sendiri saat liontin menyala dan berada di dekat Anda. Semua yang direkam sebelumnya aman.';

  @override
  String get capturePendantDisconnectedShort => 'Omi akan menyambung kembali sendiri';

  @override
  String pinPersonSubtitle(String name) {
    return 'Pertahankan $name dan nantikan mereka di percakapanmu';
  }

  @override
  String get pinPersonHonestLine => 'Omi bertanya sebelum mencocokkan suara yang mirip.';

  @override
  String speakerTagPromptHintConfirm(String name) {
    return 'Ya menaikkan keyakinan pada $name.';
  }

  @override
  String get localCopiesSection => 'Salinan Lokal';

  @override
  String get forYou => 'Untuk Anda';

  @override
  String get stopThese => 'Hentikan Ini';

  @override
  String get addToTasks => 'Tambahkan ke Tugas';

  @override
  String get showInTranscript => 'Tampilkan Transkrip';

  @override
  String tentativeTaskDueDate(String date) {
    return 'Jatuh tempo sekitar $date';
  }

  @override
  String tentativeTaskDueDateSemantics(String date) {
    return 'Perkiraan tenggat $date';
  }

  @override
  String get openTask => 'Buka Tugas';

  @override
  String get completeTask => 'Selesaikan tugas';

  @override
  String get reopenTask => 'Buka kembali tugas';

  @override
  String get addingToTasks => 'Menambahkan ke Tugas';

  @override
  String get taskAddedToTasks => 'Tugas dibuat';

  @override
  String get completedStatus => 'Selesai';

  @override
  String get notCompletedStatus => 'Tertunda';

  @override
  String get referralAffiliate => 'Program afiliasi';

  @override
  String get referralCampaignTerms =>
      'Teman mendapat diskon 10% perangkat Omi. Pembelian oleh 2 teman berbeda pertama membuka 2 bulan Pro, pembelian oleh 3 teman berbeda berikutnya 3 bulan lagi. Maksimal 5 teman dan total 5 bulan.';

  @override
  String referralMilestone(int months, int count, int target) {
    return '$months bulan Pro · $count/$target pembelian';
  }

  @override
  String get referralClaim => 'Klaim hadiah';

  @override
  String referralClaimed(int months) {
    return '$months bulan Pro diklaim';
  }

  @override
  String get referralRewardPending => 'Hadiah disimpan hingga langganan berbayar Anda berakhir.';

  @override
  String get referralCampaignTitle => 'Rekomendasikan Omi. Dapatkan Pro gratis.';

  @override
  String get referralCampaignSubtitle => 'Diskon 10% Omi untuk mereka. Hingga 5 bulan Pro untuk kamu.';

  @override
  String get referralShareInvite => 'Bagikan undangan';

  @override
  String get referralYourRewards => 'Hadiahmu';

  @override
  String get referralRewardFirstTitle => '2 bulan Pro';

  @override
  String get referralRewardFirstDetail => 'Saat 2 teman membeli Omi';

  @override
  String get referralRewardSecondTitle => '3 bulan lagi';

  @override
  String get referralRewardSecondDetail => 'Saat 3 teman lagi membeli';

  @override
  String get referralClaimShort => 'Klaim';

  @override
  String get paymentDeclinedTitle => 'Kartu Anda ditolak';

  @override
  String paymentDeclinedMonthlyMessage(String plan, String price) {
    return 'Perbarui kartu, atau dapatkan kembali $plan seharga $price per bulan';
  }

  @override
  String paymentDeclinedAutoMonthlyMessage(String yearly, String date, String monthly, String settings) {
    return 'Pembayaran tahunan Anda sebesar $yearly tidak berhasil. Pada atau setelah $date kami akan memindahkan Anda ke paket bulanan seharga $monthly per bulan. Perbarui kartu Anda untuk tetap di paket tahunan, atau batalkan di $settings.';
  }

  @override
  String get monthlyMoveTitle => 'Anda sekarang menggunakan paket bulanan';

  @override
  String monthlyMoveMessage(String date, String price, String settings, String email) {
    return 'Pada $date, $price ditagih dan paket diperpanjang setiap bulan. Batalkan di $settings. Untuk pengembalian dana, kirim email ke $email.';
  }

  @override
  String get trialChargeDeclinedMessage => 'Paket Omi Anda tidak dimulai. Perbarui kartu Anda untuk mengaktifkannya.';

  @override
  String paymentDeclinedKeepPlanMessage(String plan) {
    return 'Perbarui kartu untuk tetap menggunakan $plan';
  }

  @override
  String paymentDeclinedMessage(Object plan) {
    return 'Perbarui kartu untuk mendapatkan kembali $plan';
  }

  @override
  String get hasLinkedTasksLabel => 'Memiliki tugas tertaut';

  @override
  String get hasTasksFilter => 'Dengan tugas';

  @override
  String firmwareUpdateNotInstalledMessage(String version) {
    return 'The update didn\'t install. Your pendant is still on $version. Please try again.';
  }

  @override
  String firmwareUpdateNotInstalledCv1Message(String version) {
    return 'Pembaruan tidak terpasang. Liontin Anda tetap berfungsi dengan firmware saat ini ($version). Hubungi dukungan alih-alih mencoba pembaruan lagi.';
  }

  @override
  String get firmwareUpdateUnconfirmedMessage =>
      'Couldn\'t confirm the update. Your pendant hasn\'t reconnected yet. Keep it nearby and check its firmware version before trying again.';

  @override
  String get firmwareUpdateUnconfirmedTitle => 'Update Not Confirmed';

  @override
  String get firmwareVerifyingInstallation => 'Confirming installation… This may take up to 3 minutes.';

  @override
  String get monthlySwitchTitle => 'Beralih ke Bulanan';

  @override
  String monthlySwitchPlanValue(String plan, String price) {
    return '$plan, $price per bulan';
  }

  @override
  String monthlySwitchNote(String yearly) {
    return 'Menggantikan tagihan tahunan $yearly yang belum dibayar. Diperpanjang tiap bulan. Batalkan kapan saja.';
  }

  @override
  String get monthlySwitchDeclined => 'Pembayaran ditolak. Paket Anda tidak berubah.';

  @override
  String get monthlySwitchUnavailable => 'Peralihan belum tersedia saat ini. Perbarui kartu Anda saja.';

  @override
  String get monthlySwitchDoneTitle => 'Anda sekarang bayar bulanan';

  @override
  String monthlySwitchDoneBody(String price) {
    return '$price dibayar hari ini. Diperpanjang tiap bulan.';
  }

  @override
  String get processingDeleteScopeChanged => 'Daftar pemrosesan berubah. Tinjau daftar dan coba lagi.';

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
      other: '$limitString menit gratis',
      one: '$limitString menit gratis',
    );
    return '$usedString dari $_temp0 terpakai';
  }

  @override
  String freeMinutesResets(String date) {
    return 'Diatur ulang $date';
  }

  @override
  String get freeCapBody => 'Transkripsi cloud gratis Anda dijeda.';

  @override
  String get omiProPlanName => 'Omi Pro';

  @override
  String get freeCapProUnlimited => 'Transkripsi cloud tanpa batas';

  @override
  String get freeCapProAccuracy => 'Akurasi terbaik';

  @override
  String get freeCapProWaiting => 'Mentranskripsi rekaman Anda yang menunggu';

  @override
  String get planChoiceRowTitle => 'Pilih cara melanjutkan transkripsi';

  @override
  String get planChoiceRowSubtitle => 'Omi Pro atau di ponsel ini';

  @override
  String get freeCapPhoneSubtitle => 'Gratis. Tetap aktif sampai Anda beralih kembali.';

  @override
  String get transcribingOnThisPhone => 'Mentranskripsi di ponsel ini';

  @override
  String get getPro => 'Dapatkan Pro';

  @override
  String get unlock => 'Buka';

  @override
  String get transcribeWith => 'Transkripsi dengan';

  @override
  String get omiCloud => 'Cloud Omi';

  @override
  String get thisPhone => 'Ponsel ini';

  @override
  String get onDeviceReady => 'Siap';

  @override
  String cloudMinutesLeft(int left, int limit, String date) {
    return 'Sisa $left dari $limit mnt · diatur ulang $date';
  }

  @override
  String cloudMinutesAvailable(int minutes) {
    return '$minutes menit cloud tersedia';
  }

  @override
  String get switchBack => 'Beralih Kembali';

  @override
  String get setUpThisPhone => 'Siapkan ponsel ini';

  @override
  String get speechRecognition => 'Pengenalan ucapan';

  @override
  String get audioStaysOnPhone => 'Audio tetap di ponsel Anda';

  @override
  String onDeviceModelDownloadSize(int size) {
    return 'Unduhan $size MB';
  }

  @override
  String get downloadNow => 'Unduh Sekarang';

  @override
  String get onWifiLater => 'Nanti via Wi-Fi';

  @override
  String get conversationWritingSummary => 'Menulis ringkasan Anda…';

  @override
  String get onTheWayServerWork => 'Pekerjaan yang dilaporkan server';

  @override
  String get finishNothingToProcess => 'Belum ada yang perlu diproses.';

  @override
  String get finishStillProcessing => 'Masih diproses. Ini akan muncul di Beranda.';

  @override
  String get finishBackToHome => 'Kembali ke Beranda';

  @override
  String get conversationSummaryWhenItEnds => 'Ringkasan saat percakapan ini berakhir';

  @override
  String get deviceUploadsWaitingOnServer => 'Unggahan menunggu di server';

  @override
  String get syncSectionUploaded => 'Terunggah';

  @override
  String get deviceUploadsWaitingOnServerSubtitle => 'Audio Anda aman di perangkat atau ponsel Anda';

  @override
  String conversationSummaryThrough(String time) {
    return 'Ringkasan hingga $time';
  }

  @override
  String get conversationRecentTranscript => 'Transkrip Terbaru';

  @override
  String get finishAlreadySaved => 'Sudah tersimpan. Ada di Beranda.';

  @override
  String get finishAudioNotReceived => 'Audio masih dalam perjalanan.';

  @override
  String get finishFailedOffline => 'Tidak berhasil. Audiomu aman.';

  @override
  String get finishFailed => 'Tidak berhasil. Audiomu aman.';

  @override
  String get micBlockedCannotRecord => 'Izinkan mikrofon untuk merekam.';

  @override
  String get couldNotStartRecording => 'Tidak bisa memulai perekaman.';

  @override
  String get restorePurchasesFailed => 'Tidak bisa memeriksa paketmu.';

  @override
  String get firmwareCheckFailed => 'Tidak bisa memeriksa pembaruan.';

  @override
  String get conversationStillPublic => 'Masih dibagikan lewat tautan.';

  @override
  String get goalSaveFailed => 'Tidak bisa menyimpan tujuanmu.';

  @override
  String get goalDeleteFailed => 'Tidak bisa menghapus. Tujuan dikembalikan.';

  @override
  String get goalsLoadFailed => 'Tidak bisa memuat tujuanmu.';

  @override
  String get missingTargetEndedRecording => 'Rekaman itu sudah berakhir.';

  @override
  String get missingTargetMemory => 'Kenangan itu sudah tidak ada.';

  @override
  String get missingTargetTask => 'Tugas itu sudah tidak ada.';

  @override
  String get missingTargetConversation => 'Tidak bisa membuka percakapan ini.';

  @override
  String get couldNotRefreshConversations => 'Tidak bisa memuat ulang.';

  @override
  String get connectDeviceForOfflineSync => 'Hubungkan Omi-mu untuk sinkronisasi.';

  @override
  String get useDifferentAccountMessage => 'Kamu akan keluar, dan setelan Omi di ponsel ini akan direset.';

  @override
  String get rayBanMetaNotFoundAfterSetup => 'Kacamata tidak ditemukan. Apakah sudah menyala?';

  @override
  String get couldNotMoveTask => 'Tidak bisa memindahkan tugas.';

  @override
  String lockedTasksKept(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Terhapus. $count tugas terkunci dipertahankan.',
      one: 'Terhapus. 1 tugas terkunci dipertahankan.',
    );
    return '$_temp0';
  }

  @override
  String get settingNotSaved => 'Tidak bisa menyimpan perubahan itu.';

  @override
  String get couldNotLoadNotificationSettings => 'Tidak bisa memuat setelanmu.';

  @override
  String get waitForOmiToFinish => 'Tunggu Omi selesai.';

  @override
  String get voiceNoteTooShort => 'Terlalu pendek. Tahan untuk merekam.';

  @override
  String get submitAppMissingFields => 'Tambahkan nama, deskripsi, gambar, kategori, dan kapabilitas untuk mengirim.';

  @override
  String get appSetupNotFinished => 'Penyiapan belum selesai.';

  @override
  String get finishNothingKeptTitle => 'Tidak Ada yang Perlu Disimpan';

  @override
  String get submitAppFinishDetails => 'Lengkapi detail kapabilitas dan harga di atas untuk mengirim.';

  @override
  String get finishNothingNew => 'Belum ada yang baru.';

  @override
  String get takingLongerThanUsual => 'Lebih lama dari biasanya. Akan muncul di Beranda.';

  @override
  String get couldNotCheckOnIt => 'Tidak bisa memeriksanya. Coba lagi.';

  @override
  String get upgradeToOpenThisOne => 'Upgrade untuk membuka yang ini.';

  @override
  String get missingTargetConversationGone => 'Percakapan itu sudah dihapus.';

  @override
  String get cantConnectRightNow => 'Tidak bisa terhubung saat ini.';

  @override
  String get loadOlderFailed => 'Tidak bisa memuat yang lebih lama. Ketuk untuk mencoba lagi.';

  @override
  String listeningWithDuration(String duration) {
    return 'Mendengarkan · $duration';
  }

  @override
  String get conversationLiveNoEdits => 'Tunggu sampai selesai untuk mengubahnya.';

  @override
  String get finishedSummaryReady => 'Ringkasan siap';

  @override
  String get writingSummaryStatus => 'Menulis ringkasan…';

  @override
  String get stillWorkingOnIt => 'Masih dikerjakan.';

  @override
  String get deviceReadyToUse => 'Siap digunakan';

  @override
  String get firmwareUpdateFirmwareTooOld =>
      'Firmware perangkat Anda terlalu lama untuk pembaruan ini. Hubungi dukungan untuk bantuan memperbarui perangkat Anda.';

  @override
  String get firmwareUpdateAppRequired =>
      'Pembaruan firmware ini memerlukan aplikasi Omi versi lebih baru. Perbarui aplikasi dari toko aplikasi Anda, lalu periksa lagi.';

  @override
  String get quietPayerTitle => 'Tidak ada rekaman dalam 5 hari';

  @override
  String get quietPayerMessage => 'Periksa Omi Anda.';

  @override
  String get quietPayerCheck => 'Periksa';

  @override
  String get playManageSubscription => 'Kelola langganan';

  @override
  String get playBilledByGoogle => 'Ditagih oleh Google Play';

  @override
  String get playPurchasePending => 'Pembayaran tertunda. Omi Pro dimulai setelah Google Play mengonfirmasinya.';

  @override
  String get playRestoreOtherSignIn =>
      'Omi Pro Anda ada di akun lain. Masuk dengan akun yang digunakan untuk membeli atau hubungi dukungan.';

  @override
  String get playRestoreUnavailable => 'Pembelian Anda tidak dapat diverifikasi. Coba lagi atau hubungi dukungan.';

  @override
  String get playRestoreSwitch => 'Ganti akun';

  @override
  String get playRestoreSupport => 'Hubungi Dukungan';

  @override
  String get playPurchaseOtherAccount => 'Pembelian Google Play ini milik akun Omi lain.';

  @override
  String get playPurchaseNotConfirmed => 'Kami belum bisa mengonfirmasi pembelian. Kami akan mencoba lagi otomatis.';

  @override
  String get playRenewalTerms =>
      'Diperpanjang otomatis dengan harga yang ditampilkan sampai Anda membatalkan. Kelola atau batalkan kapan saja di Google Play.';

  @override
  String get playPaidAppUnavailable => 'Tidak tersedia di Android';

  @override
  String get pageNotAvailableInApp => 'Halaman ini tidak tersedia di aplikasi.';

  @override
  String get shopOrderPlacedCheckEmail => 'Pesanan dibuat. Periksa email Anda untuk konfirmasinya.';

  @override
  String get prepaidCodeOnlyEntry => 'Tukarkan kode prabayar';

  @override
  String get prepaidCodeOnlyDiscountError =>
      'Hanya kode yang sudah dibayar penuh di muka yang dapat ditukarkan di sini.';

  @override
  String get prepaidCodeEntry => 'Punya kode?';

  @override
  String get prepaidCodeTitle => 'Tukarkan kode';

  @override
  String get prepaidCodeFieldHint => 'Masukkan kode Anda';

  @override
  String get prepaidCodeRedeem => 'Tukarkan';

  @override
  String get prepaidCodeRedeemed => 'Kode berhasil ditukarkan';

  @override
  String prepaidCodeResult(String reason) {
    String _temp0 = intl.Intl.selectLogic(
      reason,
      {
        'invalid': 'Kode ini tidak valid. Periksa dan coba lagi.',
        'used': 'Kode ini sudah digunakan.',
        'expired': 'Kode ini sudah kedaluwarsa.',
        'hasPlan': 'Anda sudah memiliki paket. Kode Anda tidak digunakan. Tukarkan setelah paket Anda berakhir.',
        'notPrepaid': 'Kode ini tidak bisa ditukarkan di sini. Gunakan saat memilih paket.',
        'notEligible': 'Kode ini tidak bisa digunakan di akun ini.',
        'rateLimited': 'Terlalu banyak percobaan. Coba lagi nanti.',
        'other': 'Terjadi kesalahan. Silakan coba lagi.',
      },
    );
    return '$_temp0';
  }

  @override
  String get playStripeBilledOnWeb => 'Ditagih melalui omi.me. Batalkan di sini kapan saja.';

  @override
  String get playStripeBilledOnWebShort => 'Ditagih melalui omi.me.';

  @override
  String playStripePlanPaused(String plan) {
    return 'Paket $plan kamu sedang dijeda.';
  }

  @override
  String get firmwareNewestSupportedForDevice =>
      'Perangkat Anda sudah menggunakan versi firmware terbaru yang didukung';

  @override
  String get firmwareSyncRecordingsFirstTitle => 'Sinkronkan rekaman Anda terlebih dahulu';

  @override
  String get firmwareSyncRecordingsFirstMessage =>
      'Beberapa rekaman masih berada di perangkat Anda. Biarkan rekaman tersebut selesai disinkronkan ke ponsel Anda, lalu mulai pembaruan.';

  @override
  String get deleteFromServerTitle => 'Hapus di semua tempat?';

  @override
  String get deleteFromServerMessage =>
      'Rekaman ini sudah diunggah tetapi belum ditranskripsi. Menghapusnya juga menghapus salinannya di server Omi secara permanen, sehingga tidak akan pernah ditranskripsi. Tindakan ini tidak dapat dibatalkan.';

  @override
  String get deletedRecordingAlreadyTranscribed => 'Sudah ditranskripsi. Hapus percakapannya untuk menghapusnya.';

  @override
  String get deletedRecordingWillBeProcessed =>
      'Rekaman ini akan tetap diproses. Kamu bisa menghapus percakapan setelah muncul.';

  @override
  String get deleteRecordingKeepsConversation =>
      'Menghapus di sini menghapus salinan di ponsel. Percakapan dari rekaman yang sudah ditranskripsikan tetap tersimpan.';

  @override
  String get batteryRestartToRefresh => 'Mulai ulang Omi untuk menyegarkan';

  @override
  String get transcriptHoldLineHint => 'Tekan dan tahan sebuah baris untuk menamai siapa yang berbicara.';

  @override
  String get experimentalDesign => 'Desain eksperimental';

  @override
  String get experimentalDesignDescription => 'Coba desain baru sebelum dirilis.';

  @override
  String get endConversationShort => 'Akhiri';

  @override
  String get storageUploadedTitle => 'Sudah diunggah';

  @override
  String get storageUploadedSubtitle => 'Sudah ditranskripsi. Menghapus salinan di ponsel tidak menghilangkan apa pun.';

  @override
  String get storageFreeUpSpace => 'Kosongkan ruang penyimpanan';

  @override
  String get storageNotUploadedTitle => 'Belum diunggah';

  @override
  String get storageNotUploadedWarning => 'Menghapus akan menghilangkan audio ini secara permanen.';

  @override
  String get storageDeleteEverything => 'Hapus semuanya';

  @override
  String storageFreeUpTitle(String duration) {
    return 'Kosongkan $duration?';
  }

  @override
  String get storageFreeUpMessage =>
      'Menghapus salinan audio yang sudah ditranskripsi dari ponsel ini. Percakapan Anda tetap ada.';

  @override
  String get storageDeletePendingMessage =>
      'Audio ini belum diunggah, sehingga tidak bisa dipulihkan. Sinkronisasi dijeda selama penghapusan.';

  @override
  String storageDeleteAllTitle(String duration) {
    return 'Hapus semua $duration audio?';
  }

  @override
  String storageDeleteAllMessage(String duration) {
    return 'Termasuk $duration yang belum diunggah dan tidak bisa dipulihkan. Sinkronisasi dijeda selama penghapusan.';
  }

  @override
  String get storageDeleteAllUploadedMessage =>
      'Menghapus semua rekaman yang disimpan di ponsel ini. Percakapan Anda tetap ada.';

  @override
  String get storageClearStopping => 'Menghentikan sinkronisasi…';

  @override
  String storageClearDeleting(String progress) {
    return 'Menghapus… $progress';
  }

  @override
  String get storageClearVerifying => 'Memeriksa yang tersisa…';

  @override
  String storageClearDone(String duration) {
    return 'Terhapus $duration';
  }

  @override
  String storageClearPartial(String deleted, String remaining) {
    return 'Terhapus $deleted. $remaining tidak bisa dihapus.';
  }

  @override
  String storageClearOmiUnreachable(String duration) {
    return '$duration masih di Omi Anda. Hubungkan dan coba lagi.';
  }

  @override
  String get storageClearFailed => 'Gagal menghapus. Coba lagi.';

  @override
  String get syncDetailsBeingChecked => 'Salinan cadangan percakapan yang tersimpan';

  @override
  String get consentPromisesTitle => 'Percakapan Anda tetap milik Anda';

  @override
  String get consentPromiseEncrypted => 'Data dienkripsi saat dikirim dan disimpan.';

  @override
  String get consentPromiseOpenSource => 'Omi bersifat sumber terbuka, jadi siapa pun bisa memeriksa fungsinya.';

  @override
  String get consentPromiseDeleteAnytime => 'Hapus percakapan apa pun atau semua data Anda kapan saja.';

  @override
  String get consentPromiseNoTraining => 'Mitra AI kami tidak melatih model mereka menggunakan percakapan Anda.';

  @override
  String get permissionPrimingBlocked => 'Ini dinonaktifkan di Setelan. Aktifkan di sana untuk menggunakannya.';

  @override
  String get permissionPrimingNotificationsTitle => 'Dapatkan tindak lanjut segera setelah siap';

  @override
  String get permissionPrimingNotificationsBody =>
      'Omi mengirim ringkasan percakapan, pengingat tugas, dan balasan dari aplikasi Anda. Anda bisa mengubahnya kapan saja di Setelan.';

  @override
  String get permissionPrimingNotificationsCta => 'Izinkan notifikasi';

  @override
  String get permissionPrimingNotificationsSample => 'Percakapan Anda dengan Sam: 3 tindak lanjut untuk dikirim';

  @override
  String get permissionPrimingLocationTitle => 'Ingat di mana percakapan terjadi';

  @override
  String get permissionPrimingLocationBody =>
      'Omi menggunakan lokasi Anda untuk mencatat tempat terjadinya percakapan dan memberikan jawaban lokal di chat (seperti cuaca dan tempat terdekat) dengan AI dan penelusuran web. Anda dapat mengubahnya kapan saja di Pengaturan.';

  @override
  String get permissionPrimingLocationCta => 'Izinkan akses lokasi';

  @override
  String get permissionPrimingLocationSample => 'Kopi dengan Sam · Pusat kota';

  @override
  String get permissionPrimingBackgroundTitle => 'Biarkan Omi tetap berjalan di latar belakang';

  @override
  String get pairingHavingTrouble => 'Ada masalah?';

  @override
  String get pairingHoldCloseTitle => 'Dekatkan Omi ke ponsel';

  @override
  String get pairingLookingForOmi => 'Mencari Omi…';

  @override
  String get pairingConnecting => 'Menghubungkan…';

  @override
  String get pairingConnected => 'Terhubung';

  @override
  String get pairingClosedCheckLight => 'Tidak ada lampu? Tekan tombol sekali untuk menyalakannya.';

  @override
  String get pairingClosedCheckCharge => 'Masih tidak ada lampu? Isi daya beberapa menit.';

  @override
  String get pairingClosedCheckNear => 'Dekatkan perangkat Anda ke ponsel, lalu coba lagi.';

  @override
  String get pairingPickerClosed => 'Tidak ada perangkat yang dipilih.';

  @override
  String get pairingReadyTitle => 'Omi Anda siap';

  @override
  String get firstMemoryListeningDevice => 'Mendengarkan melalui Omi';

  @override
  String get firstMemoryListeningPhone => 'Mendengarkan melalui ponsel';

  @override
  String get firstMemoryMicrophoneNeeded => 'Omi memerlukan mikrofon agar bisa mendengar Anda.';

  @override
  String get firstMemoryAllowMicrophone => 'Izinkan mikrofon';

  @override
  String get firstMemoryCouldNotStart => 'Omi tidak bisa mulai mendengarkan. Anda bisa melewati ini untuk sekarang.';

  @override
  String get firstMemoryFreeTalkTitle => 'Ceritakan minggu Anda kepada Omi';

  @override
  String get firstMemoryFreeTalkDevice =>
      'Langsung bicara saja. Omi Anda sudah mendengarkan, tanpa perlu menekan tombol.';

  @override
  String get firstMemoryFreeTalkPhone => 'Langsung bicara saja. Untuk saat ini Omi mendengarkan melalui ponsel Anda.';

  @override
  String get firstMemoryFreeTalkHints =>
      'Contohnya: pekerjaan Anda, kegiatan yang Anda sukai, atau siapa yang akan Anda temui minggu ini.';

  @override
  String get firstMemoryTranscriptPlaceholder => 'Ucapan Anda akan muncul di sini saat Anda berbicara.';

  @override
  String get pairingAddDevice => 'Tambahkan Perangkat';

  @override
  String get pairingAddDeviceHint => 'Nyalakan perangkat dan dekatkan ke ponsel, lalu ketuk Tambahkan Perangkat.';

  @override
  String get pairingLookingForDevice => 'Mencari perangkat…';

  @override
  String get pairingConnectFailed =>
      'Tidak dapat terhubung. Pastikan lampunya merah dan perangkat berada di dekat ponsel Anda, atau pilih perangkat lain.';

  @override
  String get pairingPickerUnavailable => 'Kami tidak dapat memulai proses menghubungkan. Coba lagi sebentar lagi.';

  @override
  String get pairingSetupFailed => 'Penyiapan belum selesai. Dekatkan perangkat ke ponsel dan coba lagi.';

  @override
  String get deviceOnboardingSkipStep => 'Lewati langkah ini';

  @override
  String get voiceProfileNotesOnTheWay => 'Catatan Anda sedang menuju Beranda';

  @override
  String get voiceProfileRecordingInProgress =>
      'Omi sedang merekam percakapan. Buka percakapan itu di bagian atas Beranda dan ketuk “Akhiri Percakapan”, lalu kembali untuk mengajari Omi suara Anda.';

  @override
  String playbackSkipBack(String seconds) {
    return 'Mundur $seconds detik';
  }

  @override
  String playbackSkipForward(String seconds) {
    return 'Maju $seconds detik';
  }

  @override
  String speakerTalkTime(String duration) {
    return 'Waktu bicara $duration';
  }

  @override
  String speakerClipPlay(String time) {
    return 'Putar klip pada $time';
  }

  @override
  String get speakerClipStop => 'Hentikan klip';

  @override
  String playbackSpeedChange(String speed) {
    return 'Ubah kecepatan ke $speed';
  }

  @override
  String get deviceCatchUpFromOmi => 'dari Omi Anda';

  @override
  String get deviceNotUploading => 'Tidak diunggah';

  @override
  String get deviceSafeOnPhone => 'aman di ponsel ini';

  @override
  String deviceUploadingQueue(String duration) {
    return '$duration sedang diunggah';
  }

  @override
  String get onTheWayMovingFromOmi =>
      'Memindahkan audio dari Omi ke ponsel ini. Percakapan akan terisi seiring audio tiba.';

  @override
  String get uploadsNotGoingThrough => 'Unggahan tidak berhasil';

  @override
  String uploadsSafeOnPhone(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count rekaman aman di ponsel ini. Omi akan mencoba lagi secara otomatis.',
      one: '1 rekaman aman di ponsel ini. Omi akan mencoba lagi secara otomatis.',
    );
    return '$_temp0';
  }

  @override
  String get syncDetailsCouldNotUpload => 'Tidak dapat diunggah';

  @override
  String get localAudioKeepRecent => '7 hari terakhir';

  @override
  String get localAudioKeepAlways => 'Selalu';

  @override
  String get localAudioKeepRecentSubtitle => 'Percakapan terbaru langsung diputar. Hingga 2 GB.';

  @override
  String get localAudioKeepAlwaysSubtitle => 'Semua rekaman tersimpan di ponsel ini.';

  @override
  String get syncCardNoNewRecordings => 'Tidak ada rekaman baru untuk disinkronkan';

  @override
  String get deviceAlsoCatchingUp => 'sedang dipindahkan dari Omi Anda';

  @override
  String localAudioKeepDays(int days) {
    return '$days hari';
  }

  @override
  String get localAudioKeepUntilDeleted => 'Sampai Anda menghapusnya';

  @override
  String get localAudioKeepCurrentSubtitle =>
      'Setelan Anda saat ini. Pilih salah satu opsi di bawah untuk mengubahnya.';

  @override
  String get localAudioKeepRecentConfirmTitle => 'Simpan hanya 7 hari terakhir?';

  @override
  String get localAudioKeepRecentConfirmMessage =>
      'Audio yang berusia lebih dari 7 hari akan dihapus dari ponsel ini. Percakapan Anda tetap ada, begitu juga audio yang disimpan Omi di cloud.';

  @override
  String get localAudioKeepRecentConfirmAction => 'Hapus audio lama';

  @override
  String homeLockedTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count rekaman menunggu',
      one: '1 rekaman menunggu',
    );
    return '$_temp0';
  }

  @override
  String get homeLockedSubtitle => 'Tersimpan aman · buka kunci untuk membaca';

  @override
  String get homeLockedSubtitleNoPlans => 'Tersimpan aman · pemrosesan dijeda';

  @override
  String homeOlderNotesTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count catatan lama',
      one: '1 catatan lama',
    );
    return '$_temp0';
  }

  @override
  String get homeOlderNotesSubtitle => 'Lebih dari 30 hari · tidak dihapus';

  @override
  String get olderNotesTitle => 'Lebih lama dari 30 hari';

  @override
  String get olderNotesPlan =>
      'Paket gratis menampilkan catatan dari 30 hari terakhir. Pro menampilkan kembali yang lebih lama.';

  @override
  String get freeHistoryNoticeTitle => 'Catatan lama akan memerlukan Pro';

  @override
  String freeHistoryNoticeBody(String date, int days, String page) {
    return 'Mulai $date, paket gratis menampilkan catatan dari $days hari terakhir. Catatan yang lebih lama disembunyikan, bukan dihapus. Pro menampilkan semuanya kembali. Anda dapat mengekspor semuanya kapan saja di Pengaturan, di bagian $page.';
  }

  @override
  String olderNotesSafe(String page) {
    return 'Tidak ada yang dihapus. Anda dapat mengekspor semuanya di Pengaturan, di bagian $page.';
  }

  @override
  String get homeTakingLonger => 'Memakan waktu lebih lama dari biasanya';

  @override
  String get homeFinishingOpensWhenReady => 'Terbuka begitu siap';

  @override
  String get activityOnThisPhone => 'Di ponsel ini';

  @override
  String activityUnlinkedRecordings(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          'Kami tidak dapat menentukan akun yang membuat $count rekaman di ponsel ini. Rekaman tetap ada di ponsel ini.',
      many:
          'Kami tidak dapat menentukan akun yang membuat $count rekaman di ponsel ini. Rekaman tetap ada di ponsel ini.',
      few:
          'Kami tidak dapat menentukan akun yang membuat $count rekaman di ponsel ini. Rekaman tetap ada di ponsel ini.',
      one:
          'Kami tidak dapat menentukan akun yang membuat $count rekaman di ponsel ini. Rekaman tetap ada di ponsel ini.',
    );
    return '$_temp0';
  }

  @override
  String activityOnThisPhoneSummary(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count rekaman, hanya disimpan di ponsel ini',
      one: '1 rekaman, hanya disimpan di ponsel ini',
    );
    return '$_temp0';
  }

  @override
  String get activityTranscribeAll => 'Transkripsikan Semua';

  @override
  String homeRowCouldNotFinish(String title) {
    return 'Tidak dapat menyelesaikan “$title”';
  }

  @override
  String get homeRowCouldNotFinishUntitled => 'Percakapan tidak dapat diselesaikan';

  @override
  String get homeRecordingCouldNotSend => 'Rekaman tidak dapat dikirim';

  @override
  String get cancelCheckMyOmi => 'Periksa Omi Saya';

  @override
  String get firstMemoryKeepTalking => 'Terus bicara…';

  @override
  String get firstMemoryGotYourVoice => 'Suaramu sudah dikenali';

  @override
  String paywallTrialPerMonth(String price) {
    return '$price/bln';
  }

  @override
  String paywallTrialSavePercent(int percent) {
    return 'Hemat $percent%';
  }

  @override
  String get deviceOnboardingEndConversationSaved => 'Tersimpan. Percakapan baru dimulai.';

  @override
  String get deviceOnboardingDoubleTapMute => 'Bisukan / Aktifkan';

  @override
  String get pairingWakeStepPress => 'Tekan dan tahan tombol sampai Omi bergetar.';

  @override
  String get pairingWakeStepLight =>
      'Cari lampu merah yang menyala tetap atau berkedip. Lampu merah berarti perangkat menyala dan siap dipasangkan. Sudah menyala merah? Berarti siap.';

  @override
  String get pairingWakeStepClose => 'Letakkan di dekat ponsel, lalu ketuk Lanjutkan.';

  @override
  String get pairingChooseDifferentDevice => 'Pilih perangkat lain';

  @override
  String get pairingStillConnecting =>
      'Masih menghubungkan… Periksa apakah lampunya merah dan perangkat berada tepat di samping ponsel Anda.';

  @override
  String get pairingSwitchingDevice => 'Mengakhiri koneksi ini…';

  @override
  String get pairingHelpTitle => 'Bantuan pemasangan';

  @override
  String get pairingHelpLightTitle => 'Arti lampu';

  @override
  String get pairingHelpLightRed => 'Merah: menyala dan siap dipasangkan';

  @override
  String get pairingHelpLightBlinking => 'Merah berkedip: menyala dan menunggu ponsel Anda mengatur jamnya';

  @override
  String get pairingHelpLightBlue => 'Biru: terhubung ke ponsel Anda';

  @override
  String get pairingHelpLightOff =>
      'Tidak ada lampu: perangkat mati atau baterainya habis. Isi daya selama beberapa menit.';

  @override
  String get pairingHelpPowerTitle => 'Menyalakan dan mematikan';

  @override
  String get pairingHelpTurnOn => 'Menyalakan: tekan dan tahan tombol sampai Omi bergetar.';

  @override
  String get pairingHelpTurnOff => 'Mematikan: tahan tombol selama 3 detik.';

  @override
  String get pairingHelpWaitAfterOff => 'Baru saja mematikannya? Tunggu beberapa detik sebelum menyalakannya lagi.';

  @override
  String get pairingHelpStillTitle => 'Masih belum terhubung?';

  @override
  String get pairingHelpKeepClose => 'Letakkan Omi tepat di samping ponsel Anda dan nyalakan Bluetooth.';

  @override
  String get pairingHelpRestart => 'Matikan Omi, lalu nyalakan lagi dan coba kembali.';

  @override
  String get pairingHelpOtherDevices => 'Menggunakan perangkat lain? Lihat semua perangkat yang didukung';

  @override
  String get connectClaudeTitle => 'Hubungkan Claude';

  @override
  String get connectClaudeStepCopy => 'Kami menyalin tautan server Omi';

  @override
  String get connectClaudeStepAdd => 'Tempelkan ke konektor kustom';

  @override
  String get connectClaudeStepApprove => 'Ketuk Tambahkan, lalu Hubungkan, dan masuk ke Omi';

  @override
  String get connectClaudeStepRoutine => 'Beri nama Omi dan tempel yang sudah kami salin';

  @override
  String get connectClaudeStepApi => 'Ketuk API, lalu Buat';

  @override
  String get connectClaudeStepToken => 'Salin token, kembali ke sini, lalu tempel';

  @override
  String get connectClaudePasteEmpty => 'Tidak ada yang bisa ditempel. Salin dulu di Claude.';

  @override
  String get connectClaudeTokenMissing => 'Itu bukan token. Salin di Claude, lalu tempel di sini.';

  @override
  String get connectClaudeRejected => 'Claude tidak menerima token itu. Buat yang baru di Claude, lalu tempel.';

  @override
  String get connectClaudeStepLink => 'Ketuk Selesai, salin tautan API, kembali ke sini, lalu tempel';

  @override
  String get connectClaudeLinkMissing => 'Itu bukan tautan API. Salin di Claude, lalu tempel di sini.';

  @override
  String get connectClaudeOpen => 'Salin Tautan dan Buka Claude';

  @override
  String get disconnectClaude => 'Putuskan Koneksi Claude';

  @override
  String get disconnectClaudeQuestion => 'Putuskan koneksi Claude?';

  @override
  String get disconnectClaudeMessage => 'Claude tidak lagi dapat membaca memori, percakapan, atau tugas Omi Anda.';

  @override
  String connectClaudeClientIdHint(String clientId) {
    return 'Jika Claude meminta OAuth Client ID, masukkan $clientId dan biarkan client secret kosong.';
  }

  @override
  String get connectAiPromptGearHint => 'Hubungkan ChatGPT, Claude, atau agen Anda kapan saja di Pengaturan.';

  @override
  String get recapNotifyTitle => 'Rekap harian Anda siap';

  @override
  String get recapNotifyBody =>
      'Omi merangkum harimu: hal-hal penting, keputusan, dan tugas. Aktifkan notifikasi agar Anda menerima setiap rangkuman begitu siap.';

  @override
  String get recapNotifyAllow => 'Aktifkan notifikasi';

  @override
  String get livePreviewLiveTextReason => 'Lihat kata-kata Anda muncul saat Anda berbicara.';

  @override
  String paywallTrialFirstChargeOn(String date) {
    return 'Jika mulai hari ini, tagihan pertama sekitar $date';
  }

  @override
  String get storageDeleteFromPhone => 'Hapus dari ponsel ini';

  @override
  String get storageDeleteFromOmi => 'Hapus dari Omi Anda';

  @override
  String storageDeletePhoneTitle(String duration) {
    return 'Hapus $duration dari ponsel ini?';
  }

  @override
  String storageDeleteOmiTitle(String duration) {
    return 'Hapus $duration dari Omi Anda?';
  }

  @override
  String get pairingYourDevices => 'Perangkat Anda';

  @override
  String get pairingYourDevicesHint => 'Ketuk perangkat yang ingin Anda hubungkan.';

  @override
  String get pairingDeviceNearby => 'Dekat';

  @override
  String get pairingDeviceNotNearby => 'Tidak dekat';

  @override
  String get pairingDeviceChecking => 'Memeriksa…';

  @override
  String get pairingDeviceCurrent => 'Perangkat saat ini';

  @override
  String get pairingDeviceCouldNotConnect => 'Tidak dapat terhubung';

  @override
  String get pairingDeviceOptions => 'Opsi perangkat';

  @override
  String get pairingRemoveDevice => 'Hapus dari Omi';

  @override
  String get pairingRemoveDeviceFailed =>
      'Tidak dapat menghapus perangkat ini. Coba lagi, atau hapus melalui Setelan > Omi > Aksesori.';

  @override
  String get pairingPairNewDevice => 'Pasangkan Perangkat Baru';

  @override
  String get pairingNewDeviceHint =>
      'Sudah pernah menghubungkan sebelumnya? Pilih di atas. Untuk perangkat baru, nyalakan perangkat dan dekatkan ke ponsel Anda.';

  @override
  String get voiceSetupTitle => 'Ajari Omi mengenali suara';

  @override
  String voiceSetupProgress(int done, int total) {
    return '$done/$total selesai';
  }

  @override
  String get voiceSetupReadyTitle => 'Pengenalan suara aktif';

  @override
  String voiceSetupReadyCount(int count, int total) {
    return 'Suara yang dikenali Omi: $count/$total';
  }

  @override
  String get voiceSetupOwnVoice => 'Suara Anda';

  @override
  String get voiceSetupOwnVoiceDone => 'Omi mengenali suara Anda';

  @override
  String get voiceSetupOwnVoiceTodo => 'Agar Omi tidak salah mengira Anda sebagai orang lain';

  @override
  String get voiceSetupCloudAudio => 'Audio cloud';

  @override
  String get voiceSetupCloudAudioDone => 'Rekaman disimpan agar Omi bisa mempelajarinya';

  @override
  String get voiceSetupCloudAudioTodo => 'Omi mempelajari setiap suara dari rekaman yang disimpan';

  @override
  String get voiceSetupRemember => 'Ingat suara orang yang Anda sebutkan';

  @override
  String get voiceSetupRememberDone => 'Omi menyimpan sampel singkat suara setiap orang yang Anda sebutkan';

  @override
  String get voiceSetupRememberTodo => 'Omi menyimpan sampel singkat saat Anda menyebutkan seseorang';

  @override
  String get voiceSetupTurnOn => 'Aktifkan';

  @override
  String get voiceSetupTeach => 'Ajari Omi';

  @override
  String voiceBlockerRememberDetail(String name) {
    return 'Aktifkan agar Omi dapat mengenali $name lain kali.';
  }

  @override
  String get voiceBlockerCloudTitle => 'Audio cloud nonaktif';

  @override
  String voiceBlockerCloudDetail(String name) {
    return 'Omi mempelajari suara dari rekaman yang disimpan. Aktifkan audio cloud agar Omi dapat mengenali $name.';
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
    return 'Tandai $name dalam percakapan dan Omi akan menyimpan sampel suaranya yang singkat.';
  }

  @override
  String personVoiceNeedsSeconds(int seconds, String name) {
    return 'Sekitar $seconds s lagi ucapan jelas dari $name sudah cukup.';
  }

  @override
  String confidenceNextVoiceSetup(String name) {
    return 'Omi juga memerlukan sampel suara $name. Selesaikan penyiapan suara di Orang terlebih dahulu.';
  }

  @override
  String confidenceNextVoiceLabel(String name) {
    return 'Omi juga memerlukan sampel suara $name. Tandai orang tersebut dalam percakapan.';
  }

  @override
  String peopleDeletePartial(int deleted, int total) {
    return 'Tidak dapat menghapus semua: $deleted/$total dihapus. Coba lagi untuk sisanya.';
  }

  @override
  String get voiceProfileEndToTeach =>
      'Omi sedang merekam percakapan. Akhiri percakapan dan Omi akan menyimpannya seperti biasa, lalu mendengarkan suara Anda.';

  @override
  String get voiceProfileEndAndTeach => 'Akhiri Percakapan dan Ajari';

  @override
  String get voiceProfileOmiPaused => 'Omi Anda dijeda. Lanjutkan perekaman untuk mengajarkan suara Anda kepada Omi.';

  @override
  String get voiceProfileCouldNotResume => 'Perekaman tidak dapat dilanjutkan. Coba lagi.';

  @override
  String get voiceProfileCouldNotEnd => 'Percakapan tidak dapat diakhiri. Coba lagi.';

  @override
  String get voiceSetupReadyEmpty =>
      'Sebutkan nama seseorang dalam percakapan, dan Omi akan belajar mengenali suaranya';

  @override
  String get storageOnThisPhone => 'Di ponsel ini';

  @override
  String get storageOnYourOmi => 'Di Omi Anda';

  @override
  String storageOnPhoneAndOmi(String phone, String device) {
    return 'Di ponsel ini $phone · Di Omi Anda $device';
  }

  @override
  String storageDeletePendingTitle(String duration) {
    return 'Hapus $duration audio?';
  }

  @override
  String phoneKeptAudioTitle(String duration) {
    return '$duration di ponsel Anda';
  }

  @override
  String get phoneKeptAudioSubtitle =>
      'Omi menyimpan ini di ponsel Anda. Ponsel Anda mentranskripsinya secara gratis saat mengisi daya.';

  @override
  String get phoneKeptAudioTranscribing => 'Mentranskripsikan di ponsel ini…';

  @override
  String get phoneKeptAudioSettingUp => 'Menyiapkan transkripsi di ponsel';

  @override
  String get phoneKeptAudioWaitingForWifi => 'Hubungkan ke Wi-Fi untuk menyiapkan transkripsi di ponsel';

  @override
  String get phoneKeptAudioUnsupported =>
      'Ponsel ini tidak bisa melakukan transkripsi di perangkat. Upgrade ke Omi Pro untuk transkripsi cloud.';

  @override
  String get processOnPhoneNow => 'Transkripsi di Ponsel Ini';

  @override
  String get useThisMonthsMinutes => 'Gunakan Menit Bulan Ini';

  @override
  String get phoneKeptUploadStarted => 'Mengunggah dengan menit bulan ini';

  @override
  String cloudHeldAudioTitle(String duration) {
    return '$duration menunggu';
  }

  @override
  String get heldAudioWaitingTitle => 'Menunggu pemrosesan';

  @override
  String get heldAudioWaitingStatus => 'Menunggu pemrosesan';

  @override
  String get heldAudioKeptNotice => 'Tersimpan di ponsel Anda. Server kami menyimpannya selama 60 hari.';

  @override
  String get heldAudioUpgradeToProcess => 'Upgrade untuk memproses sekarang';

  @override
  String get cloudHeldAudioBody => 'Proses Sekarang menggunakan menit bulan ini, dimulai dari rekaman terbaru.';

  @override
  String get cloudHeldAudioProcessing => 'Memproses';

  @override
  String heldProcessStarted(String duration) {
    return 'Memproses $duration';
  }

  @override
  String heldProcessPartial(String processed, String left) {
    return 'Memproses $processed. $left tidak tercakup oleh menit bulan ini.';
  }

  @override
  String get heldProcessNoMinutes => 'Tidak ada menit tersisa bulan ini';

  @override
  String get heldProcessNothingWaiting => 'Tidak ada yang menunggu untuk diproses';

  @override
  String get onDeviceChargingOnly => 'Unduh hanya saat mengisi daya';

  @override
  String get onDeviceModelChoice => 'Model';

  @override
  String get onDeviceModelChoiceBody =>
      'Setiap model mendukung bahasa yang berbeda. Hanya model yang digunakan yang akan diunduh.';

  @override
  String get onDeviceModelAuto => 'Otomatis';

  @override
  String onDeviceModelAutoValue(String model) {
    return 'Otomatis ($model)';
  }

  @override
  String onDeviceModelAutoBody(String model) {
    return 'Memilih model sesuai bahasa transkripsi Anda. Model yang digunakan adalah $model.';
  }

  @override
  String get onDeviceModelParakeetBody =>
      '25 bahasa Eropa, termasuk Inggris, Spanyol, Prancis, Jerman, Italia, Portugis, Polandia, Belanda, Rusia, dan Ukraina.';

  @override
  String get onDeviceModelSenseVoiceBody => 'Mandarin, Kanton, Jepang, Korea, dan Inggris.';

  @override
  String get onDeviceModelWhisperSmallBody =>
      'Hampir 100 bahasa. Gunakan model ini jika model lain tidak mendukung bahasa Anda.';

  @override
  String get onDeviceModelWhisperBaseBody => 'Hampir 100 bahasa. Lebih kecil dan cepat, tetapi kurang akurat.';

  @override
  String get onDeviceModelLowMemory =>
      'Memori ponsel ini kurang dari 6 GB, jadi ponsel ini menggunakan Whisper base sebagai pengganti model yang lebih besar.';

  @override
  String get onDeviceModelSwitchTitle => 'Ganti model suara?';

  @override
  String onDeviceModelSwitchMessage(String model, String size) {
    return 'Model saat ini akan dihapus dari ponsel ini, lalu $model ($size) akan diunduh.';
  }

  @override
  String get onDeviceModelSwitch => 'Ganti';

  @override
  String get firmwareBatteryNeedsCharger =>
      'Letakkan Omi di pengisi dayanya untuk memperbarui. Pembacaan baterainya mungkin tidak terbaru.';

  @override
  String get pairingDeviceStillConnecting => 'Masih menghubungkan · jaga agar tetap di dekat ponsel Anda';

  @override
  String get pairingDeviceTapToRetry => 'Ketuk untuk mencoba lagi';

  @override
  String get pairingStopConnecting => 'Hentikan penghubungan';

  @override
  String pairingNotNearbyCount(int count) {
    return 'Tidak di dekat ($count)';
  }

  @override
  String get recapRecordedTitle => 'Terekam';

  @override
  String get recapRecordedExplainer => 'Suara yang terekam dalam percakapan di rekap ini.';

  @override
  String get recapScreenTimeTitle => 'Waktu layar';

  @override
  String get recapScreenTimeExplainer => 'Dari Omi untuk Mac. Jeda lebih dari 5 menit tidak dihitung.';

  @override
  String get recapNoMemories => 'Tidak ada kenangan baru di rekap ini.';

  @override
  String get recapNoTasks => 'Tidak ada tugas baru di rekap ini.';

  @override
  String get newOwnerOfferTitle => 'Sebelum kamu pergi';

  @override
  String get newOwnerOfferSubtitle => 'Dapatkan tahun pertama Omi Pro dengan harga khusus pemilik baru, hanya sekali.';

  @override
  String get newOwnerOfferPeriod => 'untuk tahun pertama';

  @override
  String newOwnerOfferThen(String regular) {
    return 'Lalu $regular/tahun. Batalkan kapan saja.';
  }

  @override
  String newOwnerOfferEnds(String date) {
    return 'Penawaran berakhir $date';
  }

  @override
  String get newOwnerOfferCta => 'Ambil penawaran';

  @override
  String newOwnerOfferFinePrint(String price, String regular) {
    return '$price ditagih hari ini. Diperpanjang dengan $regular/tahun kecuali kamu batalkan di Pengaturan > Paket & Penggunaan.';
  }

  @override
  String newOwnerOfferRowMinutesMeta(String price, String date) {
    return 'Tahun pertama Pro seharga $price sampai $date';
  }

  @override
  String get newOwnerOfferLastDayTitle => 'Hari terakhir harga pemilik baru';

  @override
  String newOwnerOfferLastDayMeta(String price, String date) {
    return 'Harga $price untuk tahun pertama Pro berakhir $date';
  }

  @override
  String get connectAgentAdd => 'Tambah Agen';

  @override
  String get connectAgentAddTitle => 'Tambah Agen';

  @override
  String get connectAgentAddHint => 'Claude Code, Codex, asisten saya…';

  @override
  String get connectAgentAddNameEmpty => 'Masukkan nama untuk agen.';

  @override
  String connectAgentAddNameTooLong(int max) {
    return 'Gunakan maksimal $max karakter.';
  }

  @override
  String get connectAgentAddNameReserved => 'Gunakan nama tanpa “(Omi app)”.';

  @override
  String connectAgentAddNameTaken(String name) {
    return 'Kamu sudah menghubungkan agen bernama $name. Buka dari daftar saja.';
  }

  @override
  String get connectAgentKeyCopiedNote =>
      'Kunci disalin. Tempel hanya ke brankas rahasia agenmu, lalu bersihkan papan klipmu.';

  @override
  String get connectAgentCopyKeyQuestion => 'Salin kuncinya langsung?';

  @override
  String connectAgentCopyKeyMessage(String name) {
    return 'Siapa pun yang punya kunci ini bisa membaca kenangan dan percakapan Omi-mu sampai kamu mencabutnya. Tempel hanya ke brankas rahasia $name, jangan pernah ke chat.';
  }

  @override
  String get connectAgentCopyKey => 'Salin kunci';

  @override
  String get connectAgentKeyWhat => 'Kunci';

  @override
  String disconnectAgentQuestion(String name) {
    return 'Putuskan sambungan $name?';
  }

  @override
  String get connectMuseStepPrompt => 'Tempel prompt ke Muse';

  @override
  String get connectMuseStepClientId => 'Masukkan ID klien Omi';

  @override
  String get connectMuseStepApprove => 'Buka tautan dan masuk ke Omi';

  @override
  String get connectMuseCopyClientId => 'Salin ID klien';

  @override
  String get connectMuseClientIdWhat => 'ID klien';

  @override
  String get homeAgentCardTitle => 'Hubungkan alat AI yang sudah Anda gunakan ke Omi';

  @override
  String get onboardingAiToolsTitle => 'AI apa yang kamu gunakan?';

  @override
  String get onboardingAiToolsOther => 'Lainnya';

  @override
  String get moreAgents => 'Agen Lainnya';

  @override
  String get moreApps => 'Aplikasi Lainnya';

  @override
  String get connectAgentAgents => 'Agen';

  @override
  String get connectAgentWaitingToConnect => 'Menunggu untuk terhubung';

  @override
  String get connectAgentLinkOnce => 'Tautan hanya berfungsi sekali dan kedaluwarsa dalam 1 jam.';

  @override
  String get connectAgentNewLinkShort => 'Tautan Baru';

  @override
  String get onboardingAiToolsNone => 'Saya tidak menggunakan alat AI';

  @override
  String get onboardingAiToolsPick => 'Pilih satu untuk menghubungkannya ke Omi.';

  @override
  String get deviceLinkNotConnected => 'Tidak terhubung';

  @override
  String deviceLinkNotConnectedSince(String time) {
    return 'Tidak terhubung sejak $time';
  }

  @override
  String deviceLinkNotNearby(String device) {
    return '$device tidak berada di dekat Anda';
  }

  @override
  String get deviceLinkNotNearbyHint => 'Dekatkan perangkat, atau pastikan baterainya terisi';

  @override
  String get yourDaysTitle => 'Hari-harimu';

  @override
  String get yourDaysPreviousWeek => 'Minggu sebelumnya';

  @override
  String get yourDaysNextWeek => 'Minggu berikutnya';

  @override
  String get yourDaysPreviousMonth => 'Bulan sebelumnya';

  @override
  String get yourDaysNextMonth => 'Bulan berikutnya';

  @override
  String get yourDaysLoadFailed => 'Tidak dapat memuat hari-harimu';

  @override
  String get yourDaysCountsPartial => 'Beberapa percakapan mungkin tidak termasuk dalam hitungan ini';

  @override
  String get yourDaysAskAboutWeek => 'Tanya Tentang Minggu Ini';

  @override
  String get yourDaysTodaySoFar => 'Hari ini sejauh ini';

  @override
  String yourDaysRecapTonight(String time) {
    return 'ringkasan malam ini pukul $time';
  }

  @override
  String get yourDaysNoRecapYet => 'Belum ada ringkasan';

  @override
  String get yourDaysWriteRecap => 'Tulis Ringkasan';

  @override
  String get yourDaysWriting => 'Menulis…';

  @override
  String get yourDaysNothingRecorded => 'Tidak ada rekaman';

  @override
  String get yourDaysLight => 'Sedikit';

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
  String get yourDaysSummarize => 'Ringkas Hari-Hari Ini';

  @override
  String get yourDaysAsk => 'Tanya Tentang Hari-Hari Ini';

  @override
  String get yourDaysSeeConversations => 'Lihat Percakapan';

  @override
  String yourDaysSummarizePrompt(String range) {
    return 'Buat ringkasan hari-hariku ($range): apa yang terjadi, apa yang saya putuskan, dan apa yang masih belum selesai.';
  }

  @override
  String get activityLogTitle => 'Log aktivitas';

  @override
  String get activityLogChangesTitle => 'Perubahan yang dilakukan Omi';

  @override
  String get activityLogHistoryTitle => 'Riwayat pemrosesan';

  @override
  String get activityLogHistoryEmpty => 'Tidak ada yang bisa ditampilkan';

  @override
  String get activityLogAllChanges => 'Semua perubahan';

  @override
  String activityLogTidiedPeople(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Merapikan $count orang',
      one: 'Merapikan 1 orang',
    );
    return '$_temp0';
  }

  @override
  String activityLogChangedMemories(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Memperbarui $count kenangan',
      one: 'Memperbarui 1 kenangan',
    );
    return '$_temp0';
  }

  @override
  String activityLogChangedTasks(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Memperbarui $count tugas',
      one: 'Memperbarui 1 tugas',
    );
    return '$_temp0';
  }

  @override
  String activityLogFixedTerms(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Memperbaiki $count ejaan',
      one: 'Memperbaiki 1 ejaan',
    );
    return '$_temp0';
  }

  @override
  String activityLogChangedConversations(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Memperbarui $count percakapan',
      one: 'Memperbarui 1 percakapan',
    );
    return '$_temp0';
  }

  @override
  String activityLogMadeChanges(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Melakukan $count perubahan',
      one: 'Melakukan 1 perubahan',
    );
    return '$_temp0';
  }

  @override
  String dayPageRecordingAt(String time) {
    return 'Rekaman · $time';
  }

  @override
  String dayPageDreamPeople(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Dream merapikan $count orang',
      one: 'Dream merapikan 1 orang',
    );
    return '$_temp0';
  }

  @override
  String dayPageDreamChanges(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Dream melakukan $count perubahan',
      one: 'Dream melakukan 1 perubahan',
    );
    return '$_temp0';
  }

  @override
  String phoneOnlyCardTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count rekaman hanya di ponsel ini',
      one: '1 rekaman hanya di ponsel ini',
    );
    return '$_temp0';
  }

  @override
  String phoneOnlySendBefore(String date) {
    return 'Kirim sebelum $date';
  }

  @override
  String get phoneOnlyTapToTryAgain => 'Ketuk untuk mencoba lagi';

  @override
  String get phoneOnlyRecordingPaused => 'Perekaman dijeda';

  @override
  String get phoneOnlySheetTitle => 'Hanya di ponsel ini';

  @override
  String get phoneOnlySheetBody => 'Omi dapat mentranskripsikan audio hingga usia 60 hari.';

  @override
  String phoneOnlyDaysLeft(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count hari tersisa',
      one: '1 hari tersisa',
      zero: 'Hari terakhir',
    );
    return '$_temp0';
  }

  @override
  String get phoneOnlyTranscribeAll => 'Transkripsikan Semua';

  @override
  String get phoneOnlyTranscribeBoth => 'Transkripsikan Keduanya';

  @override
  String get phoneOnlyRemindLater => 'Ingatkan Saya dalam 3 Hari';

  @override
  String get phoneOnlySaveAudio => 'Simpan audio';

  @override
  String get phoneOnlySaveAll => 'Simpan Semua';

  @override
  String get phoneOnlySaveFailed => 'Gagal menyimpan audio.';

  @override
  String get phoneOnlyTooOld => 'Terlalu lama untuk ditranskripsi';

  @override
  String get yourDaysAskWeekDraft => 'Ringkas minggu ini';

  @override
  String get yourDaysAskDaysDraft => 'Ringkas hari-hari ini';

  @override
  String activityLogMoreChanges(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '+$count lainnya',
      one: '+1 lainnya',
    );
    return '$_temp0';
  }

  @override
  String get connectAgentIntroTitle => 'Hubungkan Omi ke agen AI Anda';

  @override
  String get onboardingAiToolsMemoryTitle => 'Beri AI Anda ingatan';

  @override
  String get onboardingAgentExample1 => 'Priya minta faktur Halvorsen paling lambat Kamis. Buat drafnya?';

  @override
  String get onboardingAgentExample2 => 'Marcus mau bahas harga Selasa pukul 10. Kirim undangan?';

  @override
  String get onboardingAgentExample3 =>
      'Kata Dana, perpanjangan bergantung pada perbaikan onboarding. Buat draf balasan?';

  @override
  String get onboardingAgentExample4 => 'Kata Lena, acara tim pindah ke Asheville. Ubah reservasi hotel?';

  @override
  String get onboardingAgentExample5 => 'Joon perlu kuesioner keamanan sebelum telepon dengan Acme. Mulai isi?';

  @override
  String get onboardingAgentExample6 => 'Kata Ines, direksi mau data pelanggan yang berhenti, bukan omzet. Buat ulang?';

  @override
  String get onboardingAgentExample7 => 'Tom geser rapat 1:1 ke Rabu dan minta draf peta jalan sebelumnya.';

  @override
  String get onboardingAgentExample8 =>
      'Kenji ingin daftar kandidat wawancara dipangkas menjadi lima paling lambat tanggal 14. Saya pilihkan?';

  @override
  String get onboardingAgentExample9 => 'Anda janji membalas Ben soal harga uji coba usai telepon. Buat draf?';

  @override
  String get onboardingAgentExample10 => 'Tim Rosa perlu rencana migrasi tertulis sebelum rapat tinjauan Senin.';

  @override
  String get onboardingAgentExample11 => 'Mia ulang tahun Sabtu. Dia sempat menyebut jaket biru. Carikan?';

  @override
  String get onboardingAgentExample12 => 'Nenek genap 90 tahun di bulan Juni. Ingatkan untuk meneleponnya pekan itu?';

  @override
  String get onboardingAgentExample13 => 'Jonah mau kit robot merah untuk ulang tahunnya. Carikan?';

  @override
  String get onboardingAgentExample14 => 'Resital Keiko Kamis pukul 18. Geser jadwal telepon Anda di jam yang sama?';

  @override
  String get onboardingAgentExample15 => 'Saudari Ravi datang Jumat. Mau ide makan malam untuk empat orang?';

  @override
  String get onboardingAgentExample16 => 'Hari jadi Anda tanggal 14. Anda bilang Maren mau pemutar piringan hitam.';

  @override
  String get onboardingAgentExample17 => 'Hana minta resep biang sourdough Anda. Kirimkan?';

  @override
  String get onboardingAgentExample18 => 'Ibu Anda genap 60 tahun di bulan April. Mulai susun rencana ke Kyoto?';

  @override
  String get onboardingAgentExample19 => 'Anda janji kirim foto Lebaran ke Noor. Bagikan sekarang?';

  @override
  String get onboardingAgentExample20 => 'Dev mendarat Jumat pukul 09.40. Anda bilang akan menjemputnya. Catat?';

  @override
  String get onboardingAgentExample21 => 'Tukang ledeng datang Selasa pukul 8–12. Kosongkan jadwal pagi itu?';

  @override
  String get onboardingAgentExample22 =>
      'Kata montir, rem perlu diganti paling lambat Maret, biayanya US\$640. Ingatkan?';

  @override
  String get onboardingAgentExample23 => 'Bu Okafor bilang formulir karyawisata paling lambat Senin. Ingatkan?';

  @override
  String get onboardingAgentExample24 =>
      'Kata pemilik, sewa naik jadi US\$1.850 per 1 Feb. Cek tanggal pemberitahuannya?';

  @override
  String get onboardingAgentExample25 => 'Anda bilang telur dan susu oat habis. Masukkan keduanya ke daftar?';

  @override
  String get onboardingAgentExample26 => 'Kata petugas, paspor Anda kedaluwarsa Mei. Mulai urus perpanjangannya?';

  @override
  String get onboardingAgentExample27 => 'Les piano pindah ke Kamis pukul 16.15. Geser jadwal jemput Maya?';

  @override
  String get onboardingAgentExample28 => 'Kata dokter hewan, Biscuit perlu vaksin 3 Maret. Buat janji?';

  @override
  String get onboardingAgentExample29 => 'Kantor perizinan tutup pukul 16 setiap Jumat. Datang Kamis saja?';

  @override
  String get onboardingAgentExample30 => 'Akuntan Anda perlu kuitansi paling lambat 31 Jan. Buatkan folder?';

  @override
  String get onboardingAgentExample31 => 'Anda ingin belajar bahasa Portugis. Jadwalkan 10 menit sehari?';

  @override
  String get onboardingAgentExample32 => 'Katanya ramen di Jalan Kelima paling enak di kota. Sudah saya simpan.';

  @override
  String get onboardingAgentExample33 => 'Anda menyebut maraton tiga kali pekan ini. Buatkan rencana latihan?';

  @override
  String get onboardingAgentExample34 =>
      'Tiga orang rekomendasikan buku Kyoto yang sama. Sudah masuk daftar bacaan Anda.';

  @override
  String get onboardingAgentExample35 => 'Anda bilang akan menelepon balik ayah. Sisihkan 20 menit hari Minggu?';

  @override
  String get onboardingAgentExample36 => 'Saya simpan ide Anda saat jalan pulang, perpustakaan kecil di lobi.';

  @override
  String get onboardingAgentExample37 => 'Anda mau tanya Maya soal pekerjaan hari Kamis. Siapkan catatan?';

  @override
  String get onboardingAgentExample38 => 'Ringkasan kuliah memuat tiga gagasan utama dan pertanyaan Anda. Mau lihat?';

  @override
  String get onboardingAgentExample39 =>
      'Saat makan malam, Anda bilang perjalanan ke Lisboa itu pada 2019, bukan 2018. Saya cek?';

  @override
  String get onboardingAgentExample40 => 'Saat jalan kaki, Anda janji kirim resep ke Jen. Kirim sekarang?';

  @override
  String get onboardingAgentExample41 => 'Putri Anda tiga kali bertanya soal bulan. Mau jawaban yang mudah dia pahami?';

  @override
  String get onboardingAgentExample42 => 'Anda menyebut kontraktor itu “pria yang bawa van”. Mau nomor teleponnya?';

  @override
  String get onboardingAgentExample43 => 'Di lorong Anda bilang, “Bahas lagi anggarannya Kamis.” Masukkan ke kalender?';

  @override
  String get onboardingAgentExample44 => 'Lari 5 km hari Sabtu masih jadi? Mau diingatkan pukul 06.30?';

  @override
  String get onboardingAgentExample45 => 'Anda bilang ke Ana perjalanan ke Berlin batal. Batalkan reservasi hotel?';

  @override
  String get onboardingAgentExample46 => 'Katanya resto Thailand tutup pukul 10. Sekarang 9.40. Telepon dulu?';

  @override
  String get onboardingAgentExample47 => 'Anda bilang kemangi mulai layu. Ingatkan untuk menyiramnya?';

  @override
  String get homeListeningHintMessage => 'Bicara seperti biasa. Ringkasan muncul beberapa menit setelah Anda selesai.';

  @override
  String get homeSampleConversationTitle => 'Hari pertama Anda dengan Omi';

  @override
  String get homeSampleConversationLabel => 'Contoh';

  @override
  String get homeSampleConversationSummary =>
      'Klinik gigi perlu memindahkan jadwal pembersihan gigi Anda hari Kamis. Mereka menawarkan Jumat pukul 10 dan akan menahannya jika Anda menelepon balik sebelum Rabu.';

  @override
  String get homeSampleConversationTask => 'Telepon klinik gigi sebelum Rabu untuk konfirmasi Jumat pukul 10';

  @override
  String get homeSampleConversationLine1 =>
      'Halo, ini dari klinik gigi. Kami perlu memindahkan jadwal pembersihan gigi Anda hari Kamis.';

  @override
  String get homeSampleConversationLine2 => 'Jumat mungkin bisa. Saya cek dulu dan telepon balik.';

  @override
  String get homeSampleConversationLine3 =>
      'Baik. Jumat pukul 10 masih kosong. Telepon kami sebelum Rabu dan kami tahan.';

  @override
  String phoneOnlySavePreparing(int done, int total) {
    final intl.NumberFormat doneNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String doneString = doneNumberFormat.format(done);
    final intl.NumberFormat totalNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String totalString = totalNumberFormat.format(total);

    return 'Menyiapkan $doneString dari $totalString';
  }

  @override
  String phoneOnlySavePartial(int saved, int total, int failed) {
    final intl.NumberFormat savedNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String savedString = savedNumberFormat.format(saved);
    final intl.NumberFormat totalNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String totalString = totalNumberFormat.format(total);
    final intl.NumberFormat failedNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String failedString = failedNumberFormat.format(failed);

    return '$savedString dari $totalString file disimpan. $failedString tidak dapat dibaca.';
  }

  @override
  String phoneOnlySaveNoSpace(int gigabytes) {
    final intl.NumberFormat gigabytesNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String gigabytesString = gigabytesNumberFormat.format(gigabytes);

    return 'Ruang kosong tidak cukup. Menyimpan audio ini membutuhkan sekitar $gigabytesString GB.';
  }

  @override
  String phoneOnlySaveUnmatchedTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count rekaman tidak dapat dicocokkan dengan akun Anda',
      one: '1 rekaman tidak dapat dicocokkan dengan akun Anda',
    );
    return '$_temp0';
  }

  @override
  String phoneOnlySaveUnmatchedMessage(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Rekaman ini mungkin berasal dari akun lain yang pernah digunakan di ponsel ini.',
      one: 'Rekaman ini mungkin berasal dari akun lain yang pernah digunakan di ponsel ini.',
    );
    return '$_temp0';
  }

  @override
  String get phoneOnlyDownloadAll => 'Unduh semua';

  @override
  String get captureCheckSttKey => 'Periksa kunci API';

  @override
  String get captureSttAudioRefused => 'Sebagian audio tidak ditranskripsi';

  @override
  String get capturePhoneWarm => 'Ponsel hangat, dijeda';

  @override
  String cancelOfferMoreDaysBody(int days, String date) {
    return 'Dapatkan $days hari gratis lagi. Uji coba Anda kini berlaku hingga $date.';
  }

  @override
  String cancelOfferMoreDaysAccept(int days) {
    return 'Dapatkan $days Hari Gratis Lagi';
  }

  @override
  String cancelOfferMoreDaysApplied(String date) {
    return 'Selesai. Uji coba gratis Anda kini berlaku hingga $date.';
  }

  @override
  String cancelOfferPerMonthFirstYear(String price) {
    return '$price/bln untuk tahun pertama Anda';
  }

  @override
  String cancelOfferPerMonthNextYear(String price) {
    return '$price/bln untuk tahun berikutnya';
  }

  @override
  String cancelOfferBilledYearly(String amount, String date, String renewal) {
    return 'Ditagih setahun sekali: $amount pada $date, lalu $renewal per tahun. Tidak ada tagihan hari ini.';
  }

  @override
  String cancelOfferSwitchToYearly(String amount, String date, String renewal) {
    return 'Paket Anda beralih ke tahunan. Ditagih setahun sekali: $amount pada $date, lalu $renewal per tahun. Tidak ada tagihan hari ini.';
  }

  @override
  String cancelOfferStayPerMonth(String price) {
    return 'Tetap dengan $price/bln';
  }

  @override
  String cancelOfferBilledApplied(String amount, String date) {
    return 'Selesai. Anda akan ditagih $amount pada $date.';
  }

  @override
  String cancelOfferConfirmTitle(String amount, String date) {
    return '$amount ditagih pada $date';
  }

  @override
  String cancelOfferConfirmBody(String price, String renewal) {
    return 'Setara $price/bln selama setahun, lalu $renewal per tahun. Tidak ada tagihan hari ini.';
  }

  @override
  String cancelOfferConfirmSwitchBody(String price, String renewal) {
    return 'Paket Anda beralih ke tahunan. Setara $price/bln selama setahun, lalu $renewal per tahun. Tidak ada tagihan hari ini.';
  }

  @override
  String get cancelOfferConfirmKeep => 'Pertahankan paket saya';

  @override
  String get cancelTrialTitle30 => 'Dapatkan 30 hari, gratis';

  @override
  String get cancelTrialTitle45 => 'Dapatkan 15 hari lagi, gratis';

  @override
  String get cancelTrialSub30 => 'Seminggu cepat berlalu. Sebulan penuh dari kami.';

  @override
  String get cancelTrialSub45 => 'Belum yakin? Santai saja, ini dari kami.';

  @override
  String get cancelTrialBadge => 'Penawaran sekali saja';

  @override
  String get cancelTrialWas7 => '7 hari';

  @override
  String get cancelTrialWas30 => '30 hari';

  @override
  String get cancelTrialFree30 => '30 hari\ngratis';

  @override
  String get cancelTrialFree45 => '45 hari\ngratis';

  @override
  String get cancelTrialUnit => 'Omi Pro';

  @override
  String get cancelTrialToday => '\$0 hari ini';

  @override
  String get cancelTrialTodayBody => 'Semua fitur Pro tetap terbuka.';

  @override
  String get cancelTrialReminder => 'Tanpa kejutan';

  @override
  String get cancelTrialReminderBody => 'Kami akan mengingatkan 3 hari sebelum berakhir.';

  @override
  String cancelTrialTermsYear(String date, String price) {
    return 'Gratis hingga $date, lalu $price per tahun. Batalkan kapan saja sebelum itu.';
  }

  @override
  String cancelTrialTermsMonth(String date, String price) {
    return 'Gratis hingga $date, lalu $price per bulan. Batalkan kapan saja sebelum itu.';
  }

  @override
  String get cancelTrialAccept30 => 'Ambil 30 Hari Gratis';

  @override
  String get cancelTrialAccept45 => 'Ambil 15 Hari Gratis Lagi';

  @override
  String cancelPaidTitleMonth(String price) {
    return 'Bulan depan hanya $price';
  }

  @override
  String get cancelPaidTitleYear => 'Kami tanggung separuh biaya tahun depan';

  @override
  String get cancelPaidSubtitle => 'Tetap gunakan Omi Pro dan nikmati semua manfaat yang Anda miliki.';

  @override
  String cancelPaidAcceptMonth(String price) {
    return 'Dapatkan sebulan seharga $price';
  }

  @override
  String get cancelPaidAcceptYear => 'Dapatkan 6 bulan gratis';

  @override
  String get cancelPaidFreeYear => '6 bulan\ngratis';

  @override
  String get cancelPaidUnitYear => 'untuk tahun langganan berikutnya';

  @override
  String get cancelPaidUnitMonth => 'untuk sebulan penuh Omi Pro';

  @override
  String cancelPaidTodayYear(String date) {
    return 'Langganan Anda aktif hingga $date.';
  }

  @override
  String cancelPaidTodayMonth(String price, String date) {
    return 'Bulan seharga $price dimulai pada $date.';
  }

  @override
  String get cancelPaidFact => 'Semua fitur tetap terbuka';

  @override
  String get cancelPaidFactBody => 'Nikmati semua fitur Omi Pro.';

  @override
  String cancelPaidTermsMonth(String price, String date, String renewal, String renewalDate) {
    return '$price pada $date, lalu $renewal per bulan mulai $renewalDate. Batalkan kapan saja.';
  }

  @override
  String cancelPaidTermsYear(String price, String date, String renewal, String renewalDate) {
    return '$price untuk setahun pada $date, lalu $renewal per tahun mulai $renewalDate. Batalkan kapan saja.';
  }

  @override
  String get deviceCalendarTitle => 'Kalender Perangkat';

  @override
  String get deviceCalendarConnectBody => 'Sinkronkan kalender dari perangkat ini untuk catatan rapat dan chat.';

  @override
  String get deviceCalendarAccessOff => 'Akses kalender nonaktif. Aktifkan di Pengaturan.';

  @override
  String get deviceCalendarNoCalendars => 'Tidak ada kalender di perangkat ini.';

  @override
  String get deviceCalendarOnThisDevice => 'Di perangkat ini';

  @override
  String get deviceCalendarSynced => 'Kalender tersinkronisasi';

  @override
  String get paywallTrialMonthlyNoTrial => 'Tanpa uji coba gratis';

  @override
  String paywallTrialChargedToday(String price) {
    return '$price, ditagih hari ini';
  }

  @override
  String get paywallPlanHeadline => 'Inilah yang Anda dapatkan dengan Omi Pro.';

  @override
  String get syncWaitingAutoRetry =>
      'Audio Anda disimpan di ponsel ini. Omi akan terus mencoba mengunggahnya secara otomatis.';

  @override
  String get syncBackupChecking =>
      'Omi sedang memeriksa apakah server menerima semua audio yang direkam secara langsung.';

  @override
  String syncDeleteWholeRecording(int count) {
    return 'Ini akan menghapus semua $count file audio dalam rekaman ini.';
  }

  @override
  String syncPhonePending(String duration) {
    return '$duration di ponsel ini tanpa transkripsi terkonfirmasi';
  }

  @override
  String get syncReviewRecordings => 'Tinjau rekaman';

  @override
  String syncPhoneReviewBody(String duration) {
    return 'Kirim $duration rekaman dari ponsel ini ke Omi untuk transkripsi? Ini menggunakan menit cloud.';
  }

  @override
  String get syncSendToCloud => 'Kirim ke cloud';

  @override
  String get syncKeepOnPhone => 'Simpan di ponsel';

  @override
  String get syncPhoneReviewFailed =>
      'Rekaman ini saat ini tidak tersedia untuk transkripsi cloud. Silakan coba lagi nanti.';

  @override
  String get checkingRecording => 'Memeriksa perekaman…';

  @override
  String get noFailedRecordings => 'Tidak ada perekaman yang gagal';

  @override
  String get reprocessShort => 'Proses Ulang';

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
  String get taskProjects => 'Proyek';

  @override
  String get taskProjectUnknown => 'Proyek tidak tersedia';

  @override
  String get taskProjectNew => 'Proyek Baru';

  @override
  String get taskProjectRename => 'Ganti Nama Proyek';

  @override
  String get taskProjectArchive => 'Arsipkan Proyek';

  @override
  String get taskProjectRestore => 'Pulihkan Proyek';

  @override
  String get taskProjectAnchor => 'Pilih tugas yang belum ditugaskan untuk memulai proyek ini.';

  @override
  String get taskProjectName => 'Nama Proyek';

  @override
  String get taskProjectMove => 'Pindahkan ke Proyek';

  @override
  String get taskProjectError => 'Gagal memperbarui proyek. Coba lagi.';

  @override
  String get taskProjectLoadError => 'Gagal memuat proyek.';

  @override
  String get taskProjectPartial =>
      'Beberapa tugas tidak dapat dipindahkan. Pastikan proyek dan tugas memiliki tujuan yang sama.';

  @override
  String get taskProjectArchived => 'Diarsipkan';

  @override
  String get taskProjectMismatch => 'Pilih proyek terbuka dengan tujuan yang sama.';

  @override
  String taskProjectAuto(String name) {
    return 'Ditambahkan ke $name';
  }

  @override
  String get taskProjectCreateFailed => 'Gagal membuat proyek baru. Tugas ini mungkin sudah memiliki proyek.';

  @override
  String get projectCreateAction => 'Buat Proyek';

  @override
  String get projectFirstTask => 'Tugas pertama';

  @override
  String get projectChooseTask => 'Pilih tugas yang sudah ada';

  @override
  String get projectNoProjects => 'Belum ada proyek';

  @override
  String get projectEmptyHint => 'Kelompokkan tugas terkait dalam satu proyek agar tetap terkumpul.';

  @override
  String get projectAlreadyExists => 'Proyek dengan nama ini sudah ada.';

  @override
  String get projectArchivedHint => 'Pulihkan proyek ini sebelum menambahkan tugas.';

  @override
  String get projectSavedTaskRetry => 'Tugas tersimpan. Coba lagi untuk menyelesaikan pembuatan proyek.';

  @override
  String get projectUseTask => 'Gunakan tugas ini';

  @override
  String get projectChooseTitle => 'Pilih Tugas';

  @override
  String get projectCreatedFeedback => 'Proyek dibuat';

  @override
  String get taskProjectPickerTitle => 'Proyek';

  @override
  String get syncDetailsWaitingToUpload => 'Menunggu untuk diunggah';

  @override
  String get syncDetailsOnDeviceOnly => 'Hanya di perangkat';

  @override
  String get dreamReportExplainer =>
      'Dream merapikan akun Anda di latar belakang. Ia memperbaiki salah ketik dan nama yang salah dengar dalam percakapan Anda, menggabungkan duplikat, dan mengubah apa yang Anda bicarakan menjadi kenangan serta tugas yang disarankan.';

  @override
  String get dreamReportPassExplainer =>
      'Setiap eksekusi adalah satu putaran: satu pemeriksaan atas apa yang berubah di akun Anda sejak putaran sebelumnya. Anda dapat mengurungkan perubahan apa pun yang dilakukan Dream di Perubahan Terbaru.';

  @override
  String get googleTasksDueDateOnly =>
      'Tugas Anda disinkronkan ke akun Google Tasks Anda. Google Tasks menyimpan tanggal jatuh tempo tetapi tidak waktunya, jadi pengingat bawaan Omi tetap mengingatkan Anda pada waktu yang Anda tetapkan.';

  @override
  String get phoneRecordingsPickerTitle => 'Rekaman di perangkat';

  @override
  String get phoneRecordingsPickerHint =>
      'Pilih rekaman untuk ditranskripsi di cloud. Tidak ada yang dikirim sebelum kamu mengonfirmasi.';

  @override
  String get phoneRecordingsSearch => 'Cari berdasarkan hari atau waktu';

  @override
  String get phoneRecordingFromOmi => 'Dari Omi';

  @override
  String phoneRecordingsSelected(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count rekaman dipilih',
      one: '1 rekaman dipilih',
    );
    return '$_temp0';
  }

  @override
  String phoneRecordingsSendDuration(String duration) {
    return 'Kirim $duration ke cloud';
  }

  @override
  String phoneRecordingsSendTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Kirim $count rekaman ke cloud?',
      one: 'Kirim 1 rekaman ke cloud?',
    );
    return '$_temp0';
  }

  @override
  String get storageSavedBackupsTitle => 'Cadangan percakapan yang disimpan';

  @override
  String get storageSavedBackupsSubtitle =>
      'Percakapan kamu sudah tersimpan. Menghapus salinan di ponsel ini membebaskan ruang penyimpanan, tetapi celah singkat yang terlewat oleh transkripsi di perangkat tidak bisa dipulihkan.';

  @override
  String get storageDeleteBackups => 'Hapus cadangan dari ponsel ini';

  @override
  String storageDeleteBackupsTitle(String duration) {
    return 'Hapus $duration cadangan percakapan?';
  }

  @override
  String get storageDeleteBackupsMessage =>
      'Percakapan yang tersimpan tetap ada. Celah singkat yang terlewat oleh transkripsi di perangkat tidak bisa dipulihkan dari salinan ini setelahnya. Sinkronisasi dijeda selama penghapusan berlangsung.';

  @override
  String storageDeleteAllBackupsNote(String duration) {
    return 'Juga menghapus $duration cadangan percakapan yang disimpan. Celah singkat yang terlewat oleh transkripsi di perangkat tidak bisa dipulihkan setelahnya.';
  }

  @override
  String get diagnosticsHistoryUnavailable => 'Riwayat koneksi tidak tersedia';

  @override
  String get beeAudioKeyTitle => 'Kunci audio Bee';

  @override
  String get beeAudioKeyIntro =>
      'Firmware Bee 0.6.1 dan yang lebih baru mengenkripsi audio. Omi mendekripsinya di ponsel ini dengan kunci gelang Anda. Gelang yang sudah memiliki kunci tidak akan menerima kunci baru, jadi Omi memerlukan kunci yang sudah digunakannya. Ambil kunci dengan login Bee Anda, atau tempel jika Anda memilikinya. Kunci hanya perlu diambil sekali dan digunakan kembali setelahnya.';

  @override
  String get beeAudioKeyStoredNone => 'Tidak ada kunci tersimpan untuk gelang ini';

  @override
  String get beeAudioKeyStoredToken => 'Tersimpan: token kunci Bee lengkap';

  @override
  String get beeAudioKeyStoredBareKey => 'Tersimpan: kunci audio 16 byte';

  @override
  String beeAudioKeyLastConnection(String status) {
    return 'Koneksi terakhir: $status';
  }

  @override
  String get beeAudioKeyFetchTitle => 'Ambil kunci dengan login Bee Anda';

  @override
  String get beeAudioKeyFetchBody =>
      'Omi membuat permintaan yang sama seperti aplikasi Bee. Tempel token sesi Anda (header x-bee-token dari permintaan aplikasi Bee) dan frasa pemulihan Anda, atau nilai x-bee-proof dan x-bee-secret dari permintaan yang sama. Data ini hanya dikirim ke server Bee dan tidak disimpan. Hanya kunci yang diambil yang disimpan, di penyimpanan aman ponsel ini.';

  @override
  String get beeAudioKeyConnectFirst => 'Hubungkan gelang terlebih dahulu agar Omi dapat membaca ID perangkatnya.';

  @override
  String get beeAudioKeySessionTokenLabel => 'Token sesi (x-bee-token)';

  @override
  String get beeAudioKeyPassphraseLabel => 'Frasa pemulihan';

  @override
  String get beeAudioKeyOrProofSecret => 'Atau, sebagai ganti frasa pemulihan:';

  @override
  String get beeAudioKeyProofLabel => 'Bukti (x-bee-proof)';

  @override
  String get beeAudioKeySecretLabel => 'Rahasia (x-bee-secret)';

  @override
  String get beeAudioKeyFetchButton => 'Ambil kunci';

  @override
  String get beeAudioKeyFetching => 'Mengambil...';

  @override
  String get beeAudioKeyPasteTitle => 'Tempel kunci yang sudah Anda miliki';

  @override
  String get beeAudioKeyPasteBody =>
      'Tempel kunci audio 16 byte atau token kunci Bee lengkap 108 byte, dalam format hex atau base64. Seluruh frame pemasangan kunci juga bisa, awalan 18 C0 akan dihapus otomatis.';

  @override
  String get beeAudioKeyPasteLabel => 'Kunci atau token kunci';

  @override
  String get beeAudioKeyInvalid =>
      'Diperlukan kunci 16 byte atau token kunci Bee 108 byte, dalam format hex atau base64.';

  @override
  String get beeAudioKeyWrongBracelet => 'Token kunci ini diterbitkan untuk gelang lain.';

  @override
  String get beeAudioKeySave => 'Simpan kunci';

  @override
  String get beeAudioKeyReplace => 'Ganti kunci';

  @override
  String get beeAudioKeyCopy => 'Salin kunci';

  @override
  String get beeAudioKeyRemove => 'Hapus kunci';

  @override
  String get beeAudioKeyRemoveTitle => 'Hapus kunci audio Bee?';

  @override
  String get beeAudioKeyRemoveBody =>
      'Omi tidak dapat mendekripsi audio dari gelang ini sampai Anda menambahkan kunci lagi. Kunci di gelang tidak berubah. Salin kunci terlebih dahulu jika Anda ingin menyimpannya.';

  @override
  String get beeAudioKeySaved => 'Kunci disimpan. Putuskan lalu hubungkan kembali gelang untuk menggunakannya.';

  @override
  String get beeAudioKeyCopied => 'Kunci disalin. Simpan di tempat pribadi.';

  @override
  String get beeAudioKeySaveFailed => 'Tidak dapat menyimpan kunci.';

  @override
  String get beeAudioKeyFetchFailed => 'Tidak dapat mengambil kunci. Coba lagi.';

  @override
  String get beeFetchSessionRejected => 'Bee tidak menerima token sesi. Salin token baru dan coba lagi.';

  @override
  String get beeFetchRecoveryNotFound => 'Bee tidak mengembalikan kunci pemulihan untuk akun ini.';

  @override
  String get beeFetchWrongPassphrase => 'Frasa pemulihan tidak cocok. Periksa kata-katanya dan coba lagi.';

  @override
  String get beeFetchCredentialsRejected => 'Bee tidak menerima bukti dan rahasia.';

  @override
  String get beeFetchUnreadableResponse => 'Balasan Bee tidak berisi token kunci untuk gelang ini.';

  @override
  String get beeFetchNetwork => 'Tidak dapat menjangkau server Bee. Periksa koneksi Anda dan coba lagi.';

  @override
  String get beeFetchServerError => 'Server Bee mengembalikan kesalahan. Coba lagi nanti.';

  @override
  String get beeEncryptionReady => 'Audio terenkripsi berfungsi.';

  @override
  String get beeEncryptionAwaitingAudio => 'Kunci diatur. Menunggu audio dari gelang untuk memastikannya.';

  @override
  String get beeEncryptionOpus => 'Gelang mengirim audio Opus, yang belum dapat didekode Omi dari Bee.';

  @override
  String get beeEncryptionNoSecureIds => 'Gelang tidak menjawab permintaan ID aman.';

  @override
  String get beeEncryptionSealedNoKey =>
      'Gelang sudah memiliki kunci. Ambil atau tempel kunci di sini, lalu hubungkan kembali.';

  @override
  String get beeEncryptionNeedsFullToken =>
      'Gelang belum memiliki kunci dan memerlukan token kunci Bee lengkap 108 byte. Ambil dengan login Bee Anda.';

  @override
  String get beeEncryptionInstallNoReply => 'Gelang tidak merespons pemasangan kunci.';

  @override
  String get beeEncryptionInstallRejected => 'Gelang menolak token kunci.';

  @override
  String get beeEncryptionNoSessionNonce => 'Gelang tidak mengirim nonce sesi.';

  @override
  String get beeEncryptionKeyDoesNotDecrypt =>
      'Audio masuk tetapi tidak dapat didekripsi. Kunci yang tersimpan kemungkinan bukan milik gelang ini.';

  @override
  String get beeEncryptionSetupFailed => 'Penyiapan audio terenkripsi gagal. Hubungkan kembali untuk mencoba lagi.';

  @override
  String beeFirmwareNeedsKey(String name, String version) {
    return '$name Anda menjalankan firmware v$version, yang mengenkripsi audionya.\n\nOmi dapat mendekodenya setelah memiliki kunci audio gelang: buka Pengaturan Perangkat, ketuk Kunci audio Bee, ambil kunci dengan login Bee Anda atau tempel kunci yang sudah Anda miliki, lalu hubungkan kembali.\n\nSebelum kunci ditambahkan, perekaman audio tidak akan berfungsi dengan firmware ini.';
  }

  @override
  String get beeAudioKeyCopyTitle => 'Salin kunci?';

  @override
  String get beeAudioKeyCopyBody =>
      'Siapa pun yang memiliki kunci ini dapat mendekripsi audio gelang Anda, dan aplikasi lain dapat membaca papan klip. Segera tempel kunci di tempat pribadi. Omi menghapus papan klip setelah 1 menit.';

  @override
  String get restoreNoPlanHint =>
      'Tidak ditemukan paket aktif. Apakah pembelian Anda menyertakan Pro? Periksa email pesanan Anda untuk tautan atau kode.';

  @override
  String get restoreEnterCode => 'Masukkan kode';

  @override
  String get shopifyClaimUsed => 'Penawaran ini sudah diklaim.';

  @override
  String get shopifyClaimHasPlan => 'Anda sudah memiliki paket aktif.';

  @override
  String get shopifyClaimRevoked => 'Penawaran ini tidak lagi tersedia.';

  @override
  String get shopifyClaimInvalid => 'Tautan ini tidak valid. Periksa tautan asli di email pesanan Anda.';

  @override
  String get shopifyClaimFailed => 'Gagal mengklaim Omi Pro. Silakan coba lagi.';

  @override
  String shopifyClaimSuccess(String date) {
    return 'Omi Pro aktif hingga $date.';
  }

  @override
  String get playRestoreOtherSignInTitle => 'Kami menemukan Omi Pro Anda';

  @override
  String get playRestoreUnavailableTitle => 'Pemulihan tidak selesai';

  @override
  String get summaryReadingTranscript => 'Membaca transkrip…';

  @override
  String get summaryGeneratingTitle => 'Menghasilkan judul…';

  @override
  String get summarySafeToLeave => 'Berjalan di latar belakang · aman untuk ditinggal';

  @override
  String get summaryStageTranscriptReady => 'Transkrip siap';

  @override
  String get summaryStageTitleAndActionItems => 'Judul dan tugas';

  @override
  String get freePlanPhoneOnlyDesc =>
      'Paket gratis Anda melakukan transkripsi di ponsel Anda. Upgrade untuk transkripsi di cloud.';

  @override
  String get cloudHeldAudioBodyFree =>
      'Setiap kali ditekan, satu rekaman diubah menjadi transkrip, tanpa ringkasan, menggunakan menit bulan ini.';

  @override
  String get phoneKeptAudioLinkedSubtitle =>
      'Audio ini milik percakapan yang sudah disimpan, jadi ponsel Anda tidak bisa mentranskripsinya. Upgrade ke Omi Pro untuk transkripsi cloud.';

  @override
  String phoneKeptAudioMixedSubtitle(String freeAmount, String linkedAmount) {
    return 'Ponsel Anda mentranskripsi $freeAmount secara gratis saat mengisi daya. $linkedAmount sisanya milik percakapan yang sudah disimpan dan membutuhkan Omi Pro.';
  }

  @override
  String get continueOnThisPhone => 'Lanjutkan di Ponsel Ini';

  @override
  String cloudTranscriptionEndsOn(String date) {
    return 'Transkripsi cloud berakhir pada $date';
  }

  @override
  String cloudTranscriptionThrough(String date) {
    return 'Transkripsi cloud hingga $date';
  }

  @override
  String get cloudWindowPaywallBody =>
      'Pertahankan transkrip cloud instan dengan Omi Pro. Jika tidak, Omi beralih ke transkripsi di perangkat gratis tanpa batas — otomatis di malam hari saat ponsel Anda mengisi daya, atau kapan saja sesuai permintaan (menggunakan baterai).';

  @override
  String cloudWindowPaywallUnsupportedBody(String date) {
    return 'Ponsel ini tidak bisa melakukan transkripsi di perangkat. Upgrade ke Omi Pro untuk terus mentranskripsi setelah $date.';
  }

  @override
  String get phoneHelpUnsupportedTitle => 'Mengapa ponsel ini tidak bisa mentranskripsi';

  @override
  String get phoneHelpAndroid17Body =>
      'Transkripsi offline dijeda sementara di Android 17 untuk mencegah crash. Rekaman Anda tetap tersimpan dengan aman di ponsel Anda — atau upgrade ke Omi Pro untuk transkripsi cloud instan.';

  @override
  String get phoneHelpProcessorBody =>
      'Transkripsi di perangkat membutuhkan prosesor ponsel 64-bit yang didukung. Rekaman Anda tetap tersimpan dengan aman di ponsel Anda — atau upgrade ke Omi Pro untuk transkripsi cloud instan.';

  @override
  String get phoneHelpUnavailableBody =>
      'Transkripsi di perangkat belum tersedia untuk ponsel atau bahasa ini. Rekaman Anda tetap tersimpan dengan aman di ponsel Anda — atau upgrade ke Omi Pro untuk transkripsi cloud instan.';

  @override
  String get phoneHelpLinkedTitle => 'Mengapa ponsel Anda tidak bisa mentranskripsi ini';

  @override
  String get phoneHelpLinkedBody =>
      'Audio ini adalah ucapan tambahan untuk percakapan yang sudah disimpan di cloud. Mentranskripsinya di ponsel Anda akan membuat percakapan duplikat. Upgrade ke Omi Pro untuk menggabungkannya secara otomatis ke percakapan tersimpan Anda.';

  @override
  String get phoneHelpHowTitle => 'Cara kerja transkripsi ponsel';

  @override
  String get phoneHelpChargingTitle => 'Gratis semalaman saat mengisi daya';

  @override
  String get phoneHelpChargingBody =>
      'Omi mentranskripsi rekaman yang disimpan secara otomatis saat terhubung ke daya (butuh Wi-Fi sekali untuk mengunduh model ucapan).';

  @override
  String get phoneHelpOnDemandTitle => 'Sesuai permintaan kapan saja';

  @override
  String phoneHelpOnDemandBody(String button) {
    return 'Ketuk $button untuk memproses langsung (menggunakan baterai).';
  }

  @override
  String get phoneHelpProTitle => 'Instan dengan Omi Pro';

  @override
  String get phoneHelpProBody =>
      'Upgrade untuk transkrip cloud real-time dan label pembicara tanpa menunggu pengisi daya.';

  @override
  String leadAgentNeedsSetup(String name) {
    return '$name belum menyiapkan suara. Salin prompt ini dan tempelkan ke $name agar dapat menjawab tombol liontin Anda.';
  }

  @override
  String get leadAgentCopySetupPrompt => 'Salin prompt penyiapan suara';

  @override
  String leadAgentSentTo(String name) {
    return 'Terkirim ke $name';
  }

  @override
  String leadAgentSentDelivered(String name) {
    return 'Terkirim ke $name · Diterima';
  }

  @override
  String leadAgentSentQueued(String name) {
    return 'Terkirim ke $name · Mengantre';
  }

  @override
  String get personaSourcesTitle => 'Izinkan persona Anda memakai data pribadi?';

  @override
  String get personaSourcesPublishTitle => 'Jadikan persona Anda publik?';

  @override
  String personaSourcesPublicBody(String name) {
    return '“$name” bersifat publik. Orang yang mengobrol dengannya dapat belajar dari apa pun yang digunakannya.';
  }

  @override
  String get personaSourcesNow => 'Saat ini itu bisa mencakup kenangan pribadi dan percakapan terbaru Anda.';

  @override
  String personaSourcesPublishBody(String name) {
    return 'Setelah “$name” publik, orang yang mengobrol dengannya dapat belajar dari apa pun yang digunakannya. Pilih apa saja itu.';
  }

  @override
  String get personaSourcesPublicOnly => 'Gunakan Hanya Data Publik';

  @override
  String get personaSourcesPublicOnlyDetail =>
      'Hanya kenangan yang diatur publik dan postingan X Anda yang terhubung. Omi menulis ulang persona dan deskripsinya agar sesuai.';

  @override
  String get personaSourcesAllow => 'Izinkan Data Pribadi';

  @override
  String get personaSourcesAllowDetail =>
      'Juga kenangan pribadi dan percakapan terbaru Anda. Orang lain mungkin mengetahui apa isinya.';

  @override
  String get personaSourcesLater =>
      'Tidak ada yang berubah sampai Anda memilih. Anda bisa menjawab atau mengubahnya di Pengaturan, di bagian Data & Privasi.';

  @override
  String get personaSourcesChangeLater => 'Anda bisa mengubahnya nanti di Pengaturan, di bagian Data & Privasi.';

  @override
  String get personaSourcesSavedPublicOnly => 'Tersimpan. Omi sedang menulis ulang persona Anda.';

  @override
  String get personaSourcesSavedAllowed => 'Tersimpan. Persona Anda dapat memakai data pribadi.';

  @override
  String get personaSourcesSetting => 'Persona Publik';

  @override
  String get personaSourcesSettingDetail => 'Apa yang bisa dipelajari orang dari persona Anda';

  @override
  String get personaSourcesStatePublicOnly => 'Memakai kenangan publik dan postingan X saja';

  @override
  String get personaSourcesStateAllowed => 'Dapat memakai kenangan pribadi dan percakapan';

  @override
  String get personaSourcesStateUnanswered => 'Belum dipilih. Dapat memakai percakapan terbaru';

  @override
  String get freshNoOmiGetOne => 'Belum punya Omi? Dapatkan di sini';

  @override
  String get freshKickerPrivacy => 'Privasi';

  @override
  String get freshDataEncrypted => 'Terenkripsi';

  @override
  String get freshDataEncryptedDetail => 'Saat dikirim dan disimpan';

  @override
  String get freshDataOpenSource => 'Sumber terbuka';

  @override
  String get freshDataOpenSourceDetail => 'Siapa pun bisa memeriksa fungsinya';

  @override
  String get freshDataDelete => 'Hapus kapan saja';

  @override
  String get freshDataDeleteDetail => 'Percakapan mana pun, atau semua data Anda';

  @override
  String get freshKickerImportant => 'Penting';

  @override
  String get freshPermissionsTitle => 'Aktifkan notifikasi dan lokasi';

  @override
  String get freshPermissionsNoteIphone => 'iPhone Anda akan meminta izin satu per satu.';

  @override
  String get freshPermissionsNotePhone => 'Ponsel Anda akan meminta izin satu per satu.';

  @override
  String get freshSampleNotification => 'Obrolan dengan Sam: 3 tindak lanjut';

  @override
  String get freshSamplePlace => 'Ngopi dengan Sam';

  @override
  String get freshSamplePlaceDetail => 'Pusat kota · 10.30';

  @override
  String get freshNotificationsOffTitle => 'Notifikasi nonaktif';

  @override
  String get freshNotificationsOffBody =>
      'Anda tidak akan mendapatkan notifikasi saat ringkasan atau tugas sudah siap.';

  @override
  String get freshLocationOffTitle => 'Lokasi nonaktif';

  @override
  String get freshLocationOffBody => 'Percakapan Anda tidak akan menampilkan tempat terjadinya.';

  @override
  String get freshTurnOnInSettings => 'Aktifkan di Pengaturan';

  @override
  String get freshContinueWithout => 'Tetap Lanjutkan';

  @override
  String get freshMoreLanguages => 'Bahasa lainnya';

  @override
  String get freshRedLightReady => 'Lampu merah berarti Omi siap dihubungkan.';

  @override
  String get freshKickerTour => 'Tur';

  @override
  String get freshTourBody => 'Tur singkat sambil praktik. Sekitar 2 menit.';

  @override
  String get freshKickerAsk => 'Tanya';

  @override
  String get freshAskTitle => 'Omi bisa menjawab pertanyaan Anda';

  @override
  String get freshOneShortPress => 'Satu tekan singkat';

  @override
  String get freshAskOutLoud => 'Tanyakan apa saja dengan suara';

  @override
  String get freshPressAgain => 'Tekan tombol lagi setelah selesai';

  @override
  String get freshVoiceOffDetail => 'Jawaban hanya tampil di layar';

  @override
  String get freshVoiceHeadphonesDetail => 'Pribadi, hanya di telinga Anda';

  @override
  String get freshVoiceAlwaysDetail => 'Speaker ponsel saat tidak ada headphone';

  @override
  String get freshKickerPower => 'Daya';

  @override
  String get freshTurnOffTitle => 'Matikan Omi Anda';

  @override
  String get freshTurnOffDetail => 'Lampu padam dan Omi mati';

  @override
  String get freshTurnOnTitle => 'Nyalakan kembali Omi Anda';

  @override
  String get freshTurnOnPress => 'Tekan tombol sekali';

  @override
  String get freshTurnOnDetail => 'Omi bergetar dan mulai merekam lagi';

  @override
  String get freshLightBlue => 'Biru';

  @override
  String get freshLightRed => 'Merah';

  @override
  String get freshLightNone => 'Tidak menyala';

  @override
  String get freshLightReady => 'Siap dihubungkan';

  @override
  String get freshDoubleTapTitle => 'Pilih fungsi ketuk dua kali';

  @override
  String get freshMuteDetail => 'Jeda rekaman saat Anda butuh privasi';

  @override
  String get freshEndDetail => 'Simpan dan mulai yang baru';

  @override
  String get freshStarDetail => 'Tandai sebagai penting';

  @override
  String get freshAskSummary => 'Tekan, bicara, tekan lagi';

  @override
  String get freshVoiceAnswers => 'Jawaban suara';

  @override
  String get freshHoldButton => 'Tahan tombol';

  @override
  String get freshReplay => 'Ulangi tur ini kapan saja di Pengaturan.';

  @override
  String get freshKickerFirstRecording => 'Rekaman pertama';

  @override
  String get freshWorkTitle => 'Apa pekerjaan Anda?';

  @override
  String get freshWorkFounder => 'Pendiri';

  @override
  String get freshWorkManager => 'Manajer';

  @override
  String get freshWorkEngineer => 'Insinyur';

  @override
  String get freshWhyTitle => 'Mengapa Omi?';

  @override
  String get freshChooseAny => 'Boleh pilih beberapa';

  @override
  String get freshWhyMeetings => 'Rapat';

  @override
  String get freshWhyStudying => 'Belajar';

  @override
  String get freshKickerOneQuestion => 'Satu pertanyaan';

  @override
  String get freshKickerAiTools => 'Alat AI';

  @override
  String get freshAiToolsTitle => 'Beri AI Anda telinga';

  @override
  String freshAiToolsConnect(String app) {
    return 'Hubungkan $app';
  }

  @override
  String get freshKickerAlmostThere => 'Hampir selesai';

  @override
  String get freshUseOnMac => 'Gunakan Omi di Mac Anda';

  @override
  String get freshWhileYouWait => 'Sambil menunggu';

  @override
  String get freshTrialReminder => 'Kami akan mengingatkan Anda sebelum uji coba berakhir.';

  @override
  String get doubleTapAskOmi => 'Tanya Omi (ketukan tunggal nonaktif)';

  @override
  String get memoryOnlyYouCanSee => 'Only you can see this';

  @override
  String get summaryEditChanged =>
      'Ringkasan telah berubah, jadi suntingan Anda tidak disimpan. Ketuk dua kali ringkasan untuk melihat teks Anda.';

  @override
  String taskAppNotDefault(String appName) {
    return 'Pilihan Anda tersimpan, tetapi $appName belum menerima tugas Anda.';
  }

  @override
  String get chooseAList => 'Choose a list';

  @override
  String otaUnconfirmed(Object deviceName) {
    return '$deviceName belum mengonfirmasi bahwa pembaruan selesai. Tunggu sebentar, lalu coba lagi untuk memeriksa versinya.';
  }

  @override
  String get omiStillPaused => 'Omi masih dijeda';

  @override
  String get phoneCallNumberInvalid =>
      'Nomor telepon ini sepertinya tidak benar. Periksa lagi, atau tambahkan kode negara.';

  @override
  String get planChangedNowMessage => 'Paket baru Anda kini aktif.';

  @override
  String get planChangedAfterTrialMessage =>
      'Uji coba gratis Anda berlanjut. Paket baru Anda dimulai setelah uji coba berakhir.';

  @override
  String get planChangeScheduledMonthlyMessage =>
      'Perubahan dijadwalkan! Paket tahunan Anda berlanjut sampai akhir periode penagihan Anda, lalu otomatis beralih ke paket bulanan.';

  @override
  String get transcriptLineChanged => 'Baris ini berubah saat Anda mengedit. Buka lagi untuk memperbaikinya.';

  @override
  String get aiGenIconFailedSendAgain =>
      'Aplikasi Anda sudah siap, tetapi ikonnya gagal. Kirim ulang prompt Anda untuk mencoba ulang hanya ikonnya.';

  @override
  String get summaryTranscriptionFailedTitle => 'Tidak bisa mentranskrip';

  @override
  String get tasksLoadFailed => 'Tidak bisa memuat tugas Anda.';

  @override
  String get couldNotLoadTask => 'Tidak bisa memuat tugas ini';

  @override
  String get homeLockedProcess => 'Ketuk untuk memproses';

  @override
  String get processingLimitReached => 'Batas bulanan tercapai';

  @override
  String processingConfirmTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Proses $count rekaman?',
      one: 'Proses $count rekaman?',
    );
    return '$_temp0';
  }

  @override
  String processingAboutMinutes(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Sekitar $count menit',
      one: 'Sekitar $count menit',
    );
    return '$_temp0';
  }

  @override
  String processingAboutHours(num count, String hours) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Sekitar $hours jam',
      one: 'Sekitar $hours jam',
    );
    return '$_temp0';
  }

  @override
  String get waitingForSound => 'Menunggu audio';

  @override
  String get agentHandoffNotDelivered => 'Tidak terkirim';

  @override
  String get agentHandoffUnconfirmedTitle => 'Belum terkonfirmasi';

  @override
  String agentHandoffUnconfirmed(String name) {
    return '$name mungkin sudah menerima ini. Periksa $name sebelum meminta lagi.';
  }

  @override
  String agentHandoffAtLimit(String name) {
    return '$name sudah mencapai batas';
  }

  @override
  String agentHandoffNotConnected(String name) {
    return '$name tidak terhubung';
  }

  @override
  String get agentHandoffDeclined => 'Tidak dikirim. Omi tidak bisa melakukannya sendiri.';

  @override
  String get agentHandoffEarlierMessages => 'Pesan obrolan terbaru ikut dikirim.';

  @override
  String get agentHandoffIncluded => 'Disertakan dalam permintaan berikutnya.';

  @override
  String get agentHandoffAsksOnce => 'Lain kali Omi langsung mengirim, dengan pesan terbaru jika perlu.';

  @override
  String agentHandoffTakesButton(String name) {
    return '$name juga akan menjawab tombol liontin Anda, menggantikan Omi. Anda dapat mengubahnya di Integrasi.';
  }

  @override
  String get pendantButtonTitle => 'Tombol Liontin';

  @override
  String get pendantButtonOmiDetail => 'Menjawab tombol liontin Anda';

  @override
  String pendantButtonPressOnce(String name) {
    return 'Tekan sekali untuk berbicara dengan $name';
  }

  @override
  String get pendantButtonNeedsSetup => 'Perlu penyiapan suara';

  @override
  String get pendantButtonSendTest => 'Kirim Uji';

  @override
  String get pendantButtonTestDelivered => 'Terkirim';

  @override
  String pendantButtonTestDeliveredIn(int latencyMs) {
    return 'Terkirim dalam $latencyMs ms';
  }

  @override
  String get pendantButtonTestNotConfigured => 'Kotak masuk suara belum dikonfigurasi';

  @override
  String get pendantButtonTestNotListening => 'Agen sedang tidak mendengarkan saat ini';

  @override
  String get pendantButtonTestWakeUnavailable => 'Layanan pemicu tidak tersedia — coba lagi';

  @override
  String get pendantButtonTestTimeout => 'Waktu tunggu webhook habis';

  @override
  String get pendantButtonTestUrlRejected => 'URL webhook ditolak';

  @override
  String pendantButtonTestStatus(String code) {
    return 'Webhook mengembalikan $code';
  }

  @override
  String get pendantButtonTestRateLimited => 'Terlalu banyak uji. Tunggu satu menit lalu coba lagi.';

  @override
  String get pendantButtonTestFailed => 'Tidak dapat mengirim uji. Coba lagi.';

  @override
  String get updatePaymentMethod => 'Perbarui metode pembayaran';

  @override
  String storageDeleteAllUnconfirmedNote(String duration) {
    return 'Audio tanpa cadangan yang dikonfirmasi ($duration) dapat hilang secara permanen.';
  }

  @override
  String get exportIncomplete => 'Omi tidak dapat menyertakan semua data Anda. Tidak ada file yang dibagikan.';

  @override
  String get exportSaveFailed =>
      'Tidak dapat menyimpan ekspor di perangkat ini. Periksa ruang penyimpanan yang tersedia dan coba lagi.';

  @override
  String get syncInvalidFile => 'Omi tidak dapat mengunggah file dalam format ini. Hubungi dukungan untuk bantuan.';

  @override
  String get transcriptReadUnavailable => 'Kami tidak dapat memuat transkrip ini saat ini.';

  @override
  String get connectDotStepPaste => 'Tempelkan pesan yang disalin ke Dot Anda';

  @override
  String get connectDotSetUp => 'Siapkan di Dot';

  @override
  String homeOfflineUpdated(String time) {
    return 'Offline · Diperbarui $time';
  }

  @override
  String homeCouldNotRefreshUpdated(String time) {
    return 'Gagal menyegarkan · Diperbarui $time';
  }

  @override
  String homeLastUpdated(String time) {
    return 'Terakhir diperbarui $time';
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
  String get batteryAfterFirstCharge => 'Baterai muncul setelah pengisian pertama (~20–30 menit)';

  @override
  String get batteryChargingFirstReading => 'Baterai mengisi daya · pembacaan dalam ~20–30 menit';

  @override
  String get batteryFirstChargeFullLabel => 'Pengisian penuh';

  @override
  String get batteryFirstChargeFullValue => 'Sekitar 45–60 menit';

  @override
  String get batteryFirstChargeReliableLabel => 'Pembacaan andal';

  @override
  String get batteryFirstChargeReliableValue => 'Sekitar 20–30 menit di pengisi daya';

  @override
  String get batteryFirstChargeSheetBody =>
      'Persentase baterai Omi Anda menjadi andal setelah pengisian pertama. Sebelum itu, kami menyembunyikannya agar Anda tidak melihat angka yang tidak akurat.';

  @override
  String get batteryFirstChargeSheetTitle => 'Pembacaan baterai';

  @override
  String get batteryFirstChargeUnplugTip =>
      'Saat mengisi daya, pembacaan mungkin tetap tersembunyi sampai Anda melepas Omi dari pengisi daya sebentar.';

  @override
  String get pairingEmptyBlue => 'Lampu biru? Putuskan sambungan Omi dari ponsel lain Anda.';

  @override
  String get pairingEmptyRed => 'Lampu merah menyala terus atau berkedip? Pegang Omi dekat dengan iPhone Anda.';

  @override
  String get pairingEmptyWake => 'Tidak ada lampu? Tekan tombol Omi sekali. Masih belum menyala? Cas perangkatnya.';

  @override
  String get useLocationInChat => 'Gunakan lokasi di chat';

  @override
  String get useLocationInChatDesc =>
      'Bagikan lokasi Anda dengan chat Omi dan penelusuran web untuk jawaban lokal seperti cuaca dan tempat terdekat.';

  @override
  String get pairingTurnBluetoothOn => 'Aktifkan Bluetooth';

  @override
  String get pairingAndroidBluetoothOff => 'Bluetooth nonaktif. Aktifkan untuk menemukan Omi Anda.';

  @override
  String get pairingBluetoothWaiting => 'Omi akan mulai mencari begitu Bluetooth siap.';

  @override
  String get pairingBluetoothUnavailable => 'Periksa pengaturan Bluetooth di ponsel Anda dan coba lagi.';

  @override
  String get pairingNearbyDevices => 'Izinkan Perangkat Terdekat';

  @override
  String get pairingNearbyReason =>
      'Omi memerlukan izin ini untuk menemukan perangkat wearable Anda dan terhubung dengannya.';

  @override
  String get pairingLocationReason => 'Versi Android ini memerlukan akses Lokasi untuk menemukan Omi Anda.';

  @override
  String get pairingNearbySettings => 'Di Pengaturan, ketuk Izin dan izinkan Perangkat Terdekat untuk Omi.';

  @override
  String get pairingLocationSettings =>
      'Di Pengaturan, ketuk Izin dan izinkan Lokasi untuk Omi saat Anda menggunakan aplikasi.';

  @override
  String get pairingBluetoothOffTitle => 'Aktifkan Bluetooth';

  @override
  String get pairingBluetoothWaitingTitle => 'Menunggu Bluetooth';

  @override
  String get pairingBluetoothUnavailableTitle => 'Bluetooth tidak tersedia';

  @override
  String get setupGetOmiDevice => 'Dapatkan Omi';

  @override
  String get pairingErrorTryAgain => 'Kami tidak dapat terhubung. Mari coba lagi.';
}
