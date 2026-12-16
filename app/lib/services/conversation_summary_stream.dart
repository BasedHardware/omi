// The streamed summary of a conversation (v3): `GET /v1/conversations/{id}/summary/stream` mapped to
// [SummaryStreamEvent]s. A 409 means another writer holds the summary; the caller polls instead.
import 'dart:async';

import 'package:omi/backend/http/shared.dart';
import 'package:omi/backend/http/streaming_error.dart';
import 'package:omi/backend/schema/conversation_v3_wire.dart';
import 'package:omi/env/env.dart';

enum LiveRecapTrigger {
  firstOpen('first_open'),
  retry('retry'),
  timedRefresh('timed_refresh');

  const LiveRecapTrigger(this.wire);
  final String wire;
}

typedef LiveRecapRequest = ({LiveRecapTrigger trigger, String requestId, String intervalId});

/// The page can enter writing after the Finish subscription has already received sections.
/// Share only the active account's stream and forget the previews at its terminal frame.
/// Leaving the page detaches that reader without cancelling the Home subscription.
class FinishFeed {
  FinishFeed(this.active);
  final bool Function() active;
  static final _feeds = <String, FinishFeed>{};
  final _sections = <SummarySection>[];
  final _events = StreamController<SummaryStreamEvent>.broadcast();
  String? _id;

  void bind(String id) {
    if (_id == id) return;
    if (_feeds[_id] == this) _feeds.remove(_id);
    _id = id;
    _feeds[id] = this;
  }

  static Stream<SummaryStreamEvent>? follow(String id) {
    final feed = _feeds[id];
    if (feed == null || !feed.active()) return null;
    return Stream.multi((reader) {
      if (_feeds[id] != feed || !feed.active()) {
        reader.add(const SummaryFailed('stream_ended'));
        reader.close();
        return;
      }
      for (final section in feed._sections) {
        reader.add(section);
      }
      final sub = feed._events.stream.listen((event) {
        if (feed._id == id && feed.active()) {
          reader.add(event);
        } else {
          reader.add(const SummaryFailed('stream_ended'));
          reader.close();
        }
      }, onDone: reader.close);
      reader.onCancel = sub.cancel;
    });
  }

  void section(SummarySection event) {
    _sections.add(event);
    _events.add(event);
  }

  void close([SummaryStreamEvent terminal = const SummaryFailed('stream_ended')]) {
    if (_events.isClosed) return;
    if (_feeds[_id] == this) _feeds.remove(_id);
    _sections.clear();
    _events.add(terminal);
    unawaited(_events.close());
  }
}

/// Streams final notes, or a live catch-up after an explicit tap. Ends after [SummaryDone], [SummaryInProgress] or
/// [SummaryFailed]; never throws.
Stream<SummaryStreamEvent> streamConversationSummary(
  String conversationId, {
  DateTime? finishTap,
  ApiStreamingSeams? seams,
  LiveRecapRequest? recap,
  Future<void>? cancelSignal,
  bool Function()? canDispatch,
}) async* {
  final liveCatchup = recap != null;
  if (!liveCatchup && finishTap == null && seams == null) {
    final shared = FinishFeed.follow(conversationId);
    if (shared != null) {
      yield* shared;
      return;
    }
  }
  if (liveCatchup && canDispatch == null) {
    yield const SummaryFailed('missing_live_dispatch_guard');
    return;
  }
  try {
    await for (final frame in makeStreamingApiCall(
      url: '${Env.apiBaseUrl}v1/conversations/${Uri.encodeComponent(conversationId)}'
          '/summary/${liveCatchup ? 'live-catchup/' : ''}stream',
      method: 'GET',
      headers: recap != null
          ? {
              'X-Omi-Recap-Trigger': recap.trigger.wire,
              'X-Omi-Recap-Request': recap.requestId,
              'X-Omi-Recap-Interval': recap.intervalId,
              // The caller revalidates both facts immediately before a send or auth replay.
              'X-Omi-Recap-Foreground': 'true',
              'X-Omi-Recap-Speech-Eligible': 'true',
            }
          : finishTap != null
              ? {
                  'X-Omi-Finish-Stream': '1',
                  'X-Omi-Recording-Detail': '0',
                  'X-Omi-End-Tapped-At': (finishTap.millisecondsSinceEpoch / 1000).toStringAsFixed(3)
                }
              : const {'X-Omi-Recording-Detail': '1'},
      seams: seams,
      cancelSignal: cancelSignal,
      canDispatch: canDispatch,
    )) {
      final event = parseSummaryFrame(frame);
      if (event == null) continue;
      yield event;
      if (event is! SummarySection) return;
    }
    yield const SummaryFailed('stream_ended');
  } on ChatStreamException catch (e) {
    yield switch (e) {
      ChatStreamException(statusCode: 409) => const SummaryInProgress(),
      ChatStreamException(statusCode: 404, detail: 'live_recap_unavailable') when liveCatchup =>
        const SummaryFailed('live_recap_unavailable'),
      _ => SummaryFailed(e.kind.name),
    };
  }
}
