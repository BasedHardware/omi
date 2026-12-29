// What the agent rows in Integrations show, shared by Integrations, More Agents, an agent's page and the
// setup sheets, so all of them agree on what is connected and who answers the pendant button.

import 'dart:async';

import 'package:flutter/widgets.dart';

import 'package:omi/services/agent_connect/agent_card_gate.dart';
import 'package:omi/services/agent_connect/agent_connections.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/utils/analytics/registry/typed_events.dart';
import 'package:omi/utils/logger.dart';

class AgentsController extends ChangeNotifier {
  AgentsController({AgentConnectService? service, this.surface = AgentConnectOptionTappedSurface.settings})
      : service = service ?? AgentConnectService();

  final AgentConnectService service;

  /// Where the person came from, for analytics.
  final AgentConnectOptionTappedSurface surface;

  /// Called when a setup took the pendant button by itself: who has it now, and the id that had it before
  /// (null for Omi).
  void Function(String name, String? previousId)? onButtonMoved;

  static const _checkEvery = Duration(seconds: 5);
  static const _maxChecks = 60;

  AgentConnections? _connections;
  bool _failed = false;
  bool _disposed = false;
  int _loads = 0;
  int _finishedLoads = 0;
  int _saving = 0;
  int _choices = 0;
  Timer? _checks;
  int _checksLeft = 0;
  AppLifecycleListener? _lifecycle;
  bool _answeredOnboarding = false;

  /// What is connected; null until the first load.
  AgentConnections? get connections => _connections;

  /// The list never loaded.
  bool get failed => _failed && _connections == null;

  /// Whether a new choice for the pendant button is on its way: until then a press reaches the previous one.
  bool get isSavingLead => _saving > 0;

  @override
  void dispose() {
    _disposed = true;
    _checks?.cancel();
    _lifecycle?.dispose();
    // Something may have been connected here: Home's agent card checks again.
    AgentCardGate.instance.refresh();
    super.dispose();
  }

  /// Reads what is connected. Resolves false when that failed, so what is on screen may be out of date.
  Future<bool> load() async {
    final load = ++_loads;
    final choices = _choices;
    final AgentConnections loaded;
    try {
      loaded = await service.load();
    } catch (error) {
      Logger.debug('Loading agent connections failed: ${error.runtimeType}');
      if (_disposed || load < _finishedLoads) return true;
      _finishedLoads = load;
      _failed = true;
      notifyListeners();
      return false;
    }
    // A newer load may have finished first.
    if (_disposed || load < _finishedLoads) return true;
    _finishedLoads = load;
    _failed = false;
    final before = _connections;
    // An answer from before the person's own choice must not undo it.
    final chosenHere = _saving > 0 || choices != _choices;
    _connections = chosenHere ? loaded.withLeadAgent(before?.leadAgentId) : loaded;
    notifyListeners();
    final name = _connections!.leadAgentName;
    if (before != null && !chosenHere && name != null && name != before.leadAgentName) {
      onButtonMoved?.call(name, before.leadAgentId);
    }
    return true;
  }

  /// Looks again every few seconds, for five minutes with Omi on screen. What the person is setting up finishes
  /// in another app or on another computer, and nothing tells this phone.
  void expectChange() {
    _checksLeft = _maxChecks;
    _lifecycle ??= AppLifecycleListener(onStateChange: _checkWhileInFront);
    _checkWhileInFront(WidgetsBinding.instance.lifecycleState);
  }

  void _checkWhileInFront(AppLifecycleState? state) {
    _checks?.cancel();
    if (_checksLeft <= 0 || (state != null && state != AppLifecycleState.resumed)) return;
    _checks = Timer.periodic(_checkEvery, (timer) {
      if (--_checksLeft <= 0) timer.cancel();
      if (_loads == _finishedLoads) load();
    });
  }

  /// Shows [id] as the one with the pendant button (null is Omi), before the server has it.
  void showLead(String? id) {
    if (_disposed) return;
    _connections = _connections?.withLeadAgent(id);
    notifyListeners();
  }

  /// Gives the pendant button to [id], or back to Omi. Throws when the server did not take it.
  Future<bool> saveLead(String? id) async {
    _choices++;
    _saving++;
    try {
      await service.setLeadAgent(id);
    } finally {
      _choices++;
      _saving--;
      if (!_disposed) notifyListeners();
    }
    if (!_disposed) unawaited(load());
    return true;
  }

  /// Takes back everything [agent] was given. Throws when some of it is left.
  Future<void> disconnect(ConnectableAgent agent) async {
    final connections = _connections;
    if (connections == null) return;
    await service.disconnect(agent, connections);
    if (_disposed) return;
    // It is gone whatever the reload says.
    _connections = _connections?.without(agent);
    notifyListeners();
    await load();
  }

  /// Counts a tap on an agent. In onboarding the first agent chosen is also the answer to its question.
  void track(AgentConnectOptionTappedOption option, {bool tapped = true}) {
    if (tapped) const TypedEvents().emit(AgentConnectOptionTapped(surface: surface, option: option));
    if (option == AgentConnectOptionTappedOption.addAgent) return;
    if (surface != AgentConnectOptionTappedSurface.onboarding || _answeredOnboarding) return;
    _answeredOnboarding = true;
    final tool = switch (option) {
      AgentConnectOptionTappedOption.chatgpt || AgentConnectOptionTappedOption.dot => AiTool.chatgpt,
      AgentConnectOptionTappedOption.claude || AgentConnectOptionTappedOption.duet => AiTool.claude,
      AgentConnectOptionTappedOption.custom || AgentConnectOptionTappedOption.addAgent => AiTool.other,
      _ => AiTool.personalAgents,
    };
    AgentCardGate.instance.saveAiTools({tool});
    const TypedEvents().emit(OnboardingAiToolsAnswered(
      chatgpt: tool == AiTool.chatgpt,
      claude: tool == AiTool.claude,
      codingAgents: false,
      personalAgents: tool == AiTool.personalAgents,
      other: tool == AiTool.other,
      none: false,
    ));
  }
}
