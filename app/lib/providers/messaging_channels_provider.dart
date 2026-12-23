import 'package:flutter/foundation.dart';

import 'package:omi/backend/http/api/messaging_channels.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/gen/messaging_wire.g.dart' as wire;
import 'package:omi/services/experiments/chat_apps_gate.dart';

export 'package:omi/services/experiments/chat_apps_gate.dart';

/// One linked chat-app identity, as the app shows it.
@immutable
class ChannelLink {
  const ChannelLink({
    required this.id,
    required this.channelId,
    required this.provider,
    required this.externalId,
    required this.linkedAt,
    this.visibleInApp = false,
    this.voiceNotes = true,
    this.keepPrivateMemoriesInApp = true,
    this.insights = false,
    this.displayHandle,
    this.address,
  });

  factory ChannelLink.fromGenerated(wire.GeneratedChannelLink link) => ChannelLink(
        id: link.id,
        channelId: link.channel,
        provider: link.provider,
        externalId: link.externalId,
        linkedAt: link.linkedAt,
        visibleInApp: link.visibleInApp,
        voiceNotes: link.voiceNotes,
        keepPrivateMemoriesInApp: link.keepPrivateMemoriesInApp,
        insights: link.insights,
        displayHandle: link.displayHandle,
      );

  final String id;
  final String channelId;
  final String provider;
  final String externalId;
  final DateTime linkedAt;
  final bool visibleInApp;
  final bool voiceNotes;
  final bool keepPrivateMemoriesInApp;
  final bool insights;
  final String? displayHandle;

  /// The line this link texted, when the connect sheet knows it. Not sent by the links API.
  final String? address;

  ChannelLink withAddress(String? value) => ChannelLink(
        id: id,
        channelId: channelId,
        provider: provider,
        externalId: externalId,
        linkedAt: linkedAt,
        visibleInApp: visibleInApp,
        voiceNotes: voiceNotes,
        keepPrivateMemoriesInApp: keepPrivateMemoriesInApp,
        insights: insights,
        displayHandle: displayHandle,
        address: value,
      );

  ChatChannel? get channel => ChatChannel.fromWire(channelId);

  /// What the person recognizes the link by, or null when the backend only knows an opaque id.
  ///
  /// A Telegram username from the link is shown when we have one. Otherwise a numeric Telegram
  /// user id, which nobody knows, shows no handle.
  String? get handle {
    final stored = displayHandle?.trim();
    if (stored != null && stored.isNotEmpty) {
      if (channel == ChatChannel.telegram) return stored.startsWith('@') ? stored : '@$stored';
      return stored;
    }
    final id = externalId.trim();
    if (id.isEmpty) return null;
    if (channel == ChatChannel.telegram) {
      if (RegExp(r'^\d+$').hasMatch(id)) return null;
      return id.startsWith('@') ? id : '@$id';
    }
    return id;
  }

  ChannelLink copyWith({
    bool? visibleInApp,
    bool? voiceNotes,
    bool? keepPrivateMemoriesInApp,
  }) =>
      ChannelLink(
        id: id,
        channelId: channelId,
        provider: provider,
        externalId: externalId,
        linkedAt: linkedAt,
        visibleInApp: visibleInApp ?? this.visibleInApp,
        voiceNotes: voiceNotes ?? this.voiceNotes,
        keepPrivateMemoriesInApp: keepPrivateMemoriesInApp ?? this.keepPrivateMemoriesInApp,
        insights: insights,
        displayHandle: displayHandle,
      );
}

/// What the Chat apps page offers for a channel the account has not linked, from the backend's
/// `availability` map.
enum ChannelAccess {
  /// Connect as usual.
  open,

  /// Needs any paid plan: the Pro lock.
  paidPlan,

  /// Needs a specific plan (iMessage: Operator or Architect).
  channelPlan,

  /// Every seat is taken; the account can join the waitlist.
  seatCap,

  /// Every seat is taken and the account is already on the waitlist.
  waitlisted,

  /// Off, the account is being deleted, or the backend could not tell: shown as coming soon.
  unavailable,
}

/// One channel's entry in `GET /v1/messaging/links` `availability`. Content-free.
@immutable
class ChannelAvailability {
  const ChannelAvailability({required this.available, this.reason, this.waitlisted = false});

  /// Reads one `availability` value; null when it is not an object with a boolean `available`.
  static ChannelAvailability? fromJson(Object? row) {
    if (row is! Map) return null;
    final available = row['available'];
    if (available is! bool) return null;
    final reason = row['reason'];
    return ChannelAvailability(
      available: available,
      reason: reason is String ? reason : null,
      waitlisted: row['waitlisted'] == true,
    );
  }

  static const seatCapReason = 'seat_cap';

  /// After a 409 on minting: the backend has put the account on the waitlist.
  static const joinedWaitlist = ChannelAvailability(available: false, reason: seatCapReason, waitlisted: true);

  final bool available;

  /// channel_disabled | account_deletion | paid_plan | channel_plan | seat_cap | unavailable.
  final String? reason;
  final bool waitlisted;

  ChannelAccess get access {
    if (available) return ChannelAccess.open;
    return switch (reason) {
      'paid_plan' => ChannelAccess.paidPlan,
      'channel_plan' => ChannelAccess.channelPlan,
      seatCapReason => waitlisted ? ChannelAccess.waitlisted : ChannelAccess.seatCap,
      // channel_disabled, account_deletion, unavailable, and any reason this build doesn't know.
      _ => ChannelAccess.unavailable,
    };
  }
}

/// A 409 from minting means the channel's seats are full; the backend waitlists the account.
bool isSeatCapProblem(ApiProblem problem) => problem.statusCode == 409;

/// Chat-app links for the signed-in account: the gate, the list, and the actions on it.
///
/// Every server call returns its [ApiResult] so a page can tell "not allowed" (403), "gone" (404)
/// and "try again" apart. The list is never blanked by a failed refresh.
class MessagingChannelsProvider extends ChangeNotifier {
  MessagingChannelsProvider({
    MessagingChannelsApi api = const MessagingChannelsApi(),
    Future<ChatAppsConfig> Function()? readConfig,
    bool Function(String key)? readLocalFlag,
    Future<bool> Function(String key, bool value)? writeLocalFlag,
  })  : _api = api,
        _readConfig = readConfig ?? ChatAppsGate.read,
        _readLocalFlag = readLocalFlag ?? ((key) => SharedPreferencesUtil().getBool(key)),
        _writeLocalFlag = writeLocalFlag ?? ((key, value) => SharedPreferencesUtil().saveBool(key, value));

  final MessagingChannelsApi _api;
  final Future<ChatAppsConfig> Function() _readConfig;
  final bool Function(String key) _readLocalFlag;
  final Future<bool> Function(String key, bool value) _writeLocalFlag;

  static const _whatsAppWaitlistKey = 'chatAppsWhatsAppWaitlist';

  ChatAppsConfig _config = ChatAppsConfig.off;
  bool _configLoaded = false;
  List<ChannelLink> _links = const [];
  Map<ChatChannel, ChannelAvailability> _availability = const {};
  bool _linksLoaded = false;
  bool _loadingLinks = false;
  ApiProblem? _linksProblem;
  Future<void>? _loadInFlight;
  DateTime? _lastLoad;

  /// In-flight results belong to the account that requested them.
  int _loadEpoch = 0;

  @override
  void dispose() {
    _loadEpoch++;
    super.dispose();
  }

  ChatAppsConfig get config => _config;
  bool get configLoaded => _configLoaded;
  List<ChannelLink> get links => _links;
  bool get linksLoaded => _linksLoaded;
  bool get isLoadingLinks => _loadingLinks;

  /// The last list refresh's failure; known links stay listed beside it.
  ApiProblem? get linksProblem => _linksProblem;

  /// Show the Integrations entry when the surface is on, or when links exist so a person can
  /// always reach Disconnect even after the rollout or their plan changes.
  bool get showEntry => _config.enabled || _links.isNotEmpty;

  ChannelLink? linkFor(ChatChannel channel) {
    for (final link in _links) {
      if (link.channel == channel) return link;
    }
    return null;
  }

  /// The backend's word on linking [channel], or null when the backend did not send one (older
  /// backends): the page then decides from the flag payload and the plan as before.
  ChannelAvailability? availabilityFor(ChatChannel channel) => _availability[channel];

  ChannelLink? linkById(String id) {
    for (final link in _links) {
      if (link.id == id) return link;
    }
    return null;
  }

  bool get whatsAppWaitlisted => _readLocalFlag(_whatsAppWaitlistKey);

  /// Remembers the request on this device. There is no waitlist API yet.
  Future<void> joinWhatsAppWaitlist() async {
    final epoch = _loadEpoch;
    await _writeLocalFlag(_whatsAppWaitlistKey, true);
    if (epoch != _loadEpoch) return;
    notifyListeners();
  }

  /// Reads the gate and the links. Concurrent callers share one load.
  Future<void> load() {
    final last = _lastLoad;
    if (last != null && DateTime.now().difference(last) < const Duration(seconds: 60)) {
      return Future.value();
    }
    final existing = _loadInFlight;
    if (existing != null) return existing;
    late final Future<void> current;
    current = _load().whenComplete(() {
      if (identical(_loadInFlight, current)) _loadInFlight = null;
    });
    return _loadInFlight = current;
  }

  Future<void> _load() async {
    final epoch = _loadEpoch;
    final configFuture = _readConfig();
    await refreshLinks();
    final config = await configFuture;
    if (epoch != _loadEpoch) return;
    _config = config;
    _configLoaded = true;
    _lastLoad = DateTime.now();
    notifyListeners();
  }

  /// Re-reads the links. Returns the result so a waiting flow can react to a failure.
  Future<ApiResult<List<ChannelLink>>> refreshLinks() async {
    final epoch = _loadEpoch;
    _loadingLinks = true;
    notifyListeners();
    final result = await _api.listLinks();
    // Signed out meanwhile: the answer belongs to the previous account.
    if (epoch != _loadEpoch) {
      return switch (result) {
        ApiSuccess() => const ApiSuccess<List<ChannelLink>>([]),
        ApiFailure(:final problem) => ApiFailure<List<ChannelLink>>(problem),
      };
    }
    _loadingLinks = false;
    switch (result) {
      case ApiSuccess(:final data):
        _links = [for (final link in data.links) ChannelLink.fromGenerated(link)];
        // Older backends omit `availability`: an empty map keeps the plan-based behavior.
        _availability = {
          for (final entry in data.availability.entries)
            if ((ChatChannel.fromWire(entry.key), ChannelAvailability.fromJson(entry.value))
                case (final channel?, final row?))
              channel: row,
        };
        _linksLoaded = true;
        _linksProblem = null;
        notifyListeners();
        return ApiSuccess(_links);
      case ApiFailure(:final problem):
        _linksProblem = problem;
        notifyListeners();
        return ApiFailure(problem);
    }
  }

  /// Mints a one-time proof for [channel]: `token` for a deep link, `code` for the person to
  /// text. Fails with `forbidden` outside the cohort or without Pro, and with a 409 when the
  /// channel is full; the account is then on the waitlist and [availabilityFor] says so.
  Future<ApiResult<wire.GeneratedChannelLinkProof>> mintProof(
    ChatChannel channel, {
    required String kind,
  }) async {
    final endpoint = _config.endpoint(channel);
    if (endpoint == null) return const ApiFailure(ApiProblem(ApiProblemKind.forbidden));
    final epoch = _loadEpoch;
    final result = await _api.mintProof(
      channel: channel.wireId,
      provider: endpoint.provider,
      kind: kind,
    );
    if (epoch != _loadEpoch) return const ApiFailure(ApiProblem(ApiProblemKind.authTerminal));
    if (result case ApiFailure(:final problem) when isSeatCapProblem(problem)) {
      _availability = {..._availability, channel: ChannelAvailability.joinedWaitlist};
      notifyListeners();
    }
    return result;
  }

  /// Joins [channel]'s waitlist. Minting is how: a full channel answers 409 and waitlists the
  /// account. Succeeds with true when waitlisted, or false when a seat was free after all (the
  /// channel is then open to connect).
  Future<ApiResult<bool>> joinWaitlist(ChatChannel channel) async {
    final epoch = _loadEpoch;
    final result = await mintProof(channel, kind: channel == ChatChannel.imessage ? 'code' : 'token');
    if (epoch != _loadEpoch) return const ApiFailure(ApiProblem(ApiProblemKind.authTerminal));
    switch (result) {
      case ApiSuccess():
        _availability = {..._availability, channel: const ChannelAvailability(available: true)};
        notifyListeners();
        return const ApiSuccess(false);
      case ApiFailure(:final problem):
        if (isSeatCapProblem(problem)) return const ApiSuccess(true);
        return ApiFailure(problem);
    }
  }

  /// Unlinks and forgets the link locally; a 404 means it was already gone.
  Future<ApiResult<void>> unlink(ChannelLink link) async {
    final epoch = _loadEpoch;
    final result = await _api.unlink(link.id);
    if (epoch != _loadEpoch) return const ApiFailure(ApiProblem(ApiProblemKind.authTerminal));
    final gone = switch (result) {
      ApiSuccess() => true,
      ApiFailure(:final problem) => problem.kind == ApiProblemKind.notFound,
    };
    if (gone) {
      _links = [
        for (final l in _links)
          if (l.id != link.id) l,
      ];
      notifyListeners();
      return const ApiSuccess(null);
    }
    return result;
  }

  /// Applies the switch at once and reverts it if the server refuses.
  Future<ApiResult<void>> setVisibleInApp(ChannelLink link, bool visible) => _patch(
        link,
        visible,
        (l, value) => l.copyWith(visibleInApp: value),
        _api.setVisibleInApp,
      );

  Future<ApiResult<void>> setVoiceNotes(ChannelLink link, bool enabled) => _patch(
        link,
        enabled,
        (l, value) => l.copyWith(voiceNotes: value),
        _api.setVoiceNotes,
      );

  Future<ApiResult<void>> setKeepPrivateMemoriesInApp(
    ChannelLink link,
    bool enabled,
  ) =>
      _patch(
        link,
        enabled,
        (l, value) => l.copyWith(keepPrivateMemoriesInApp: value),
        _api.setKeepPrivateMemoriesInApp,
      );

  Future<ApiResult<void>> _patch(
    ChannelLink link,
    bool value,
    ChannelLink Function(ChannelLink link, bool value) apply,
    Future<ApiResult<void>> Function(String linkId, bool value) send,
  ) async {
    _replace(link.id, (l) => apply(l, value));
    final epoch = _loadEpoch;
    final result = await send(link.id, value);
    if (epoch != _loadEpoch) return const ApiFailure(ApiProblem(ApiProblemKind.authTerminal));
    if (result case ApiFailure(:final problem)) {
      if (problem.kind == ApiProblemKind.notFound) {
        _links = [
          for (final l in _links)
            if (l.id != link.id) l,
        ];
        notifyListeners();
      } else {
        _replace(link.id, (l) => apply(l, !value));
      }
    }
    return result;
  }

  void _replace(String id, ChannelLink Function(ChannelLink) change) {
    _links = [for (final l in _links) l.id == id ? change(l) : l];
    notifyListeners();
  }

  @visibleForTesting
  void debugSet({
    ChatAppsConfig? config,
    List<ChannelLink>? links,
    Map<ChatChannel, ChannelAvailability>? availability,
  }) {
    if (availability != null) _availability = availability;
    if (config != null) {
      _config = config;
      _configLoaded = true;
      _lastLoad = DateTime.now();
    }
    if (links != null) {
      _links = links;
      _linksLoaded = true;
    }
    notifyListeners();
  }
}
