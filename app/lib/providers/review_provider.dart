import 'dart:io';

import 'package:flutter/foundation.dart';

import 'package:just_audio/just_audio.dart';
import 'package:package_info_plus/package_info_plus.dart';
import 'package:path_provider/path_provider.dart';

import 'package:omi/backend/http/api/review.dart' as api;
import 'package:omi/backend/http/api/open_loops.dart' as open_loops_api;
import 'package:omi/backend/http/api/speaker_tag_prompts.dart' as speaker_api;
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/schema/open_loops.dart';
import 'package:omi/backend/schema/review.dart';
import 'package:omi/env/env.dart';
import 'package:omi/flavors.dart';
import 'package:omi/utils/logger.dart';

typedef ReviewItemsLoader = Future<ApiResult<ReviewItemsResponse>> Function();
typedef ReviewAnswerSender = Future<ApiResult<int>> Function(ReviewItem item, ReviewAnswer answer);
typedef OpenLoopCardsLoader = Future<ApiResult<OpenLoopCardsResponse>> Function();
typedef OpenLoopAnswerSender = Future<ApiResult<OpenLoopAnswerResult>> Function(
    OpenLoopCard card, OpenLoopAction action);
typedef ReviewClipLoader = Future<ApiResult<Uint8List>> Function(SpeakerItem speaker);
typedef ReleaseChannelReporter = Future<ApiResult<void>> Function(String channel, {int? appBuild});
typedef ReviewProjectsLoader = Future<ApiResult<List<EntityRef>>> Function();
typedef ConversationEntitiesLoader = Future<ApiResult<List<EntityRef>>> Function(String conversationId);

/// Plays [wav] for [itemId]; returns whether playback started.
typedef ReviewClipPlayer = Future<bool> Function(String itemId, Uint8List wav);

/// Whether the Review surface exists for this account. Unknown until the first load answers.
enum ReviewAvailability { unknown, on, off }

/// The outcome of one open-loop card answer, per request: a 409 (answered on
/// another device) stays gone and is reported differently from a send failure.
enum OpenLoopAnswerStatus { saved, conflict, failed }

/// The few questions Omi needs the user to answer, shared by the Home entry card, the Review page,
/// and the same cards shown in context (a transcript, a person page).
///
/// Answers leave the list at once; a failed send puts the item back and reports false so the
/// caller can say so.
class ReviewProvider extends ChangeNotifier {
  ReviewProvider({
    ReviewItemsLoader? loadItems,
    ReviewAnswerSender? sendAnswer,
    ReviewClipLoader? loadClip,
    ReviewClipPlayer? playClip,
    ReviewProjectsLoader? loadProjects,
    ConversationEntitiesLoader? loadConversationEntities,
    OpenLoopCardsLoader? loadOpenLoopCards,
    OpenLoopAnswerSender? sendOpenLoopAnswer,
    bool Function()? isEligible,
    ReleaseChannelReporter? reportChannel,
    String Function()? releaseChannel,
    Future<int?> Function()? appBuild,
  })  : _reportChannel = reportChannel ?? api.putReleaseChannel,
        _releaseChannel = releaseChannel ?? _defaultReleaseChannel,
        _appBuild = appBuild ?? _defaultAppBuild,
        _isEligible = isEligible ?? _defaultEligible,
        _loadItems = loadItems ?? api.getReviewItems,
        _loadConversationEntities = loadConversationEntities ?? api.getConversationEntities,
        _loadProjects = loadProjects ?? api.getProjectEntities,
        _sendAnswer = sendAnswer ?? api.answerReviewItem,
        _loadOpenLoopCards = loadOpenLoopCards ?? open_loops_api.getOpenLoopCards,
        _sendOpenLoopAnswer = sendOpenLoopAnswer ?? open_loops_api.answerOpenLoopCard,
        _loadClip = loadClip ?? _defaultLoadClip,
        _playClipOverride = playClip;

  final bool Function() _isEligible;
  final ReleaseChannelReporter _reportChannel;
  final String Function() _releaseChannel;
  final Future<int?> Function() _appBuild;
  bool _channelReported = false;
  final ReviewItemsLoader _loadItems;
  final ReviewAnswerSender _sendAnswer;
  final OpenLoopCardsLoader _loadOpenLoopCards;
  final OpenLoopAnswerSender _sendOpenLoopAnswer;
  final ReviewClipLoader _loadClip;
  final ReviewClipPlayer? _playClipOverride;
  final ReviewProjectsLoader _loadProjects;
  final ConversationEntitiesLoader _loadConversationEntities;

  /// Project names by id (project ids equal workstream ids), for grouping tasks by project.
  Map<String, EntityRef> projects = const {};

  ReviewAvailability availability = ReviewAvailability.unknown;
  List<ReviewItem> items = const [];

  /// The day's open-loop cards ("Questions for you"), outside the attention
  /// budget: at most the few the daily pass wrote, aging out with the day.
  List<OpenLoopCard> openLoopCards = const [];
  int remainingToday = 0;
  bool loading = false;
  bool loadFailed = false;
  String? playingItemId;

  final Map<String, Uint8List> _clips = {};
  AudioPlayer? _player;
  int _playbackTicket = 0;
  bool _disposed = false;
  Future<void>? _inFlight;

  /// Bumped by [clearUserData]; a load that started under an older epoch writes nothing.
  int _loadEpoch = 0;

  bool get isOn => availability == ReviewAvailability.on;

  /// The pending question about [entityId], if one is queued (shown inline on that entity's page).
  ReviewItem? questionAbout(String entityId) {
    for (final item in items) {
      final pair = item.samePerson;
      if (pair != null && (pair.left.entityId == entityId || pair.right.entityId == entityId)) return item;
    }
    return null;
  }

  /// The pending speaker question for [conversationId], if one is queued.
  ReviewItem? speakerQuestionIn(String conversationId) {
    for (final item in items) {
      if (item.speaker?.conversationId == conversationId) return item;
    }
    return null;
  }

  /// Reports this install's release channel once per session, for every build (a Store launch
  /// must clear an earlier TestFlight record). Failures are ignored; the next launch retries.
  Future<void> reportReleaseChannel() async {
    if (_channelReported) return;
    _channelReported = true;
    final result = await _reportChannel(_releaseChannel(), appBuild: await _appBuild());
    if (result case ApiFailure(:final problem)) Logger.debug('release channel not recorded: $problem');
  }

  Future<void> load() {
    final existing = _inFlight;
    if (existing != null) return existing;
    late final Future<void> current;
    current = _load().whenComplete(() {
      if (identical(_inFlight, current)) _inFlight = null;
    });
    return _inFlight = current;
  }

  /// The organizations and projects [conversationId] belongs to; empty while Review is off.
  Future<List<EntityRef>> conversationEntities(String conversationId) async {
    if (!isOn) return const [];
    return switch (await _loadConversationEntities(conversationId)) {
      ApiSuccess(:final data) => data,
      ApiFailure() => const [],
    };
  }

  Future<void> loadProjects() async {
    if (!isOn) return;
    final epoch = _loadEpoch;
    if (await _loadProjects() case ApiSuccess(:final data) when epoch == _loadEpoch) {
      projects = {for (final project in data) project.entityId: project};
      _notify();
    }
  }

  /// Forgets the signed-out account's queue so the next account starts from `unknown` (Home then
  /// loads again) and an in-flight load cannot refill it.
  Future<void> clearUserData() async {
    _loadEpoch++;
    _inFlight = null;
    availability = ReviewAvailability.unknown;
    items = const [];
    openLoopCards = const [];
    projects = const {};
    remainingToday = 0;
    loading = false;
    loadFailed = false;
    lastAnswerConflict = false;
    _clips.clear();
    _notify();
    await stopPlayback();
  }

  Future<void> _load() async {
    final epoch = _loadEpoch;
    // Availability comes from the server, including Store builds and auto-only changes.
    if (!_isEligible()) {
      availability = ReviewAvailability.off;
      openLoopCards = const [];
      _notify();
      return;
    }
    loading = true;
    _notify();
    final (itemsResult, cardsResult) = await (
      _loadItems(),
      _loadOpenLoopCards(),
    ).wait;
    if (epoch != _loadEpoch) return;
    switch (itemsResult) {
      case ApiSuccess(:final data):
        availability = ReviewAvailability.on;
        items = data.items;
        remainingToday = data.remainingToday < data.items.length ? data.items.length : data.remainingToday;
        loadFailed = false;
      case ApiFailure(:final problem):
        if (problem.kind == ApiProblemKind.notFound || problem.kind == ApiProblemKind.forbidden) {
          availability = ReviewAvailability.off;
          items = const [];
          openLoopCards = const [];
          remainingToday = 0;
        } else {
          loadFailed = true;
        }
        Logger.debug('review items unavailable: $problem');
    }
    // Cards load independently: without them the page simply looks as before.
    switch (cardsResult) {
      case ApiSuccess(:final data):
        // The cards share the Review surface — when it is off, none can exist.
        if (availability != ReviewAvailability.off) openLoopCards = data.cards;
      case ApiFailure(:final problem):
        // Keep the previous cards on a failed refresh; a failed first load stays empty.
        Logger.debug('open loop cards unavailable: $problem');
    }
    loading = false;
    _notify();
  }

  int _serverCounts = 0;

  /// True when the last failed answer was a stale suggestion (409): it stays gone.
  bool lastAnswerConflict = false;

  /// Sends [answer]. The item leaves the list immediately and comes back if the send fails,
  /// except a 409, which means the item's evidence changed and it no longer applies.
  Future<bool> answer(ReviewItem item, ReviewAnswer answer) async {
    lastAnswerConflict = false;
    final epoch = _loadEpoch;
    if (playingItemId == item.itemId) await stopPlayback();
    // Stopping takes time: the account may have left, or the list changed, since the tap.
    if (epoch != _loadEpoch) return false;
    final index = items.indexWhere((i) => i.itemId == item.itemId);
    if (index < 0) return false;
    items = [...items]..removeAt(index);
    final counted = remainingToday > 0;
    if (counted) remainingToday--;
    _notify();
    final serverCounts = _serverCounts;
    // A count the server sent meanwhile already includes this unanswered item.
    void uncount() {
      if (counted && serverCounts == _serverCounts) remainingToday++;
    }

    final sent = await _sendAnswer(item, answer);
    // Signed out meanwhile: the answer belonged to the previous account's queue.
    if (epoch != _loadEpoch) return sent is ApiSuccess;
    switch (sent) {
      case ApiSuccess(:final data):
        remainingToday = data < items.length ? items.length : data;
        _serverCounts++;
        _notify();
        return true;
      case ApiFailure(:final problem):
        Logger.debug('review answer failed: $problem');
        if (problem.statusCode == 409) {
          lastAnswerConflict = true;
          uncount();
          _notify();
          return false;
        }
        if (!items.any((i) => i.itemId == item.itemId)) {
          // Only this one: another answer may have changed the list meanwhile.
          items = [...items]..insert(index.clamp(0, items.length), item);
          uncount();
        }
        _notify();
        return false;
    }
  }

  /// Sends an open-loop card answer. The card leaves the list immediately; on
  /// failure only that card comes back, at its original position — a concurrent
  /// answer or reload that changed the list meanwhile is kept, never rolled
  /// back with a stale snapshot. A 409 means the card was answered elsewhere
  /// and stays gone.
  Future<OpenLoopAnswerStatus> answerOpenLoop(OpenLoopCard card, OpenLoopAction action) async {
    final index = openLoopCards.indexWhere((c) => c.cardId == card.cardId);
    if (index < 0) return OpenLoopAnswerStatus.failed;
    openLoopCards = [...openLoopCards]..removeAt(index);
    _notify();
    final epoch = _loadEpoch;
    final sent = await _sendOpenLoopAnswer(card, action);
    if (epoch != _loadEpoch) return sent is ApiSuccess ? OpenLoopAnswerStatus.saved : OpenLoopAnswerStatus.failed;
    switch (sent) {
      case ApiSuccess():
        return OpenLoopAnswerStatus.saved;
      case ApiFailure(:final problem):
        Logger.debug('open loop answer failed: $problem');
        if (problem.statusCode == 409) return OpenLoopAnswerStatus.conflict;
        if (!openLoopCards.any((c) => c.cardId == card.cardId)) {
          final at = index <= openLoopCards.length ? index : openLoopCards.length;
          openLoopCards = [...openLoopCards]..insert(at, card);
        }
        _notify();
        return OpenLoopAnswerStatus.failed;
    }
  }

  Future<void> togglePlay(ReviewItem item) async {
    final speaker = item.speaker;
    if (_disposed || speaker == null) return;
    final ticket = ++_playbackTicket;
    if (playingItemId == item.itemId) {
      await stopPlayback();
      return;
    }
    playingItemId = item.itemId;
    _notify();
    var wav = _clips[item.itemId];
    if (wav == null) {
      switch (await _loadClip(speaker)) {
        case ApiSuccess(:final data):
          wav = data;
        case ApiFailure(:final problem):
          Logger.debug('review clip unavailable: $problem');
      }
    }
    if (_disposed || ticket != _playbackTicket) return;
    var played = false;
    if (wav != null && wav.isNotEmpty) {
      _clips[item.itemId] = wav;
      final playClip = _playClipOverride;
      played = playClip != null ? await playClip(item.itemId, wav) : await _playWithJustAudio(wav, ticket);
    }
    if (_disposed || ticket != _playbackTicket) return;
    // Playback has finished (or never started); either way the clip is no longer playing.
    if (playingItemId == item.itemId) playingItemId = null;
    if (!played) Logger.debug('review clip did not play');
    _notify();
  }

  Future<void> stopPlayback() async {
    _playbackTicket++;
    await _player?.stop();
    if (playingItemId != null) {
      playingItemId = null;
      _notify();
    }
  }

  Future<bool> _playWithJustAudio(Uint8List wav, int ticket) async {
    File? file;
    try {
      final directory = await getTemporaryDirectory();
      if (_disposed || ticket != _playbackTicket) return false;
      file = File('${directory.path}/review_clip_$ticket.wav');
      await file.writeAsBytes(wav, flush: true);
      final player = _player ??= AudioPlayer();
      await player.stop();
      if (_disposed || ticket != _playbackTicket) return false;
      await player.setFilePath(file.path);
      // Completes when playback stops, so the temporary file outlives the clip.
      await player.play();
      return true;
    } catch (error) {
      Logger.debug('review clip playback failed: ${error.runtimeType}');
      return false;
    } finally {
      if (file != null) {
        try {
          await file.delete();
        } catch (_) {}
      }
    }
  }

  static Future<int?> _defaultAppBuild() async {
    try {
      return int.tryParse((await PackageInfo.fromPlatform()).buildNumber);
    } catch (_) {
      return null;
    }
  }

  static String _defaultReleaseChannel() =>
      Env.isTestFlight ? 'testflight' : (F.env == Environment.prod ? 'app_store' : 'dev');

  static bool _defaultEligible() => true;

  static Future<ApiResult<Uint8List>> _defaultLoadClip(SpeakerItem speaker) => speaker_api.getSpeakerTagPromptClip(
        conversationId: speaker.conversationId,
        start: speaker.start,
        end: speaker.end,
      );

  void _notify() {
    if (!_disposed) notifyListeners();
  }

  @override
  void dispose() {
    _loadEpoch++;
    _disposed = true;
    _player?.dispose();
    super.dispose();
  }
}
