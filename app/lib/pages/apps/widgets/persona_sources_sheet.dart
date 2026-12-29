// Asks the owner of an AI persona whether it may use their private memories and recent
// conversations. Three moments share this one sheet: once on Home for a persona that is already
// public, when a persona is made public, and from Settings, under Data & Privacy.

import 'dart:async';

import 'package:flutter/material.dart';

import 'package:omi/backend/http/api/apps.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/gen/apps_wire.g.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// What a persona may use. [wireName] is the server's `private_sources`.
enum PersonaSources {
  publicOnly('public_only'),
  allowed('allowed');

  const PersonaSources(this.wireName);

  final String wireName;
}

/// How the sheet closed: with a choice, or put off with its last button. Null from
/// [showPersonaSourcesSheet] is a swipe or a tap outside.
typedef PersonaSourcesAnswer = ({PersonaSources? choice});

typedef LoadPersonaSources = Future<List<GeneratedPersonaSources>?> Function();
typedef SavePersonaSources = Future<bool> Function(String appId, String privateSources);

extension PersonaSourcesState on GeneratedPersonaSources {
  /// Public, and its owner has not chosen.
  bool get needsAnswer => !private && !answered;
}

Future<PersonaSourcesAnswer?> showPersonaSourcesSheet(
  BuildContext context, {
  required String name,
  bool publishing = false,
  bool usesPrivateNow = false,
  bool fromSettings = false,
}) {
  final l10n = context.l10n;
  return showOmiSheet<PersonaSourcesAnswer>(
    context: context,
    title: publishing ? l10n.personaSourcesPublishTitle : l10n.personaSourcesTitle,
    // Putting it off is its own button, so an accidental swipe is not taken for an answer.
    showCloseButton: false,
    builder: (_) => _PersonaSourcesBody(
      name: name,
      publishing: publishing,
      usesPrivateNow: usesPrivateNow,
      fromSettings: fromSettings,
    ),
  );
}

class _PersonaSourcesBody extends StatelessWidget {
  const _PersonaSourcesBody({
    required this.name,
    required this.publishing,
    required this.usesPrivateNow,
    required this.fromSettings,
  });

  final String name;
  final bool publishing;
  final bool usesPrivateNow;
  final bool fromSettings;

  void _answer(BuildContext context, PersonaSources? choice) {
    // A second tap while the sheet closes must not pop the page underneath.
    if (ModalRoute.of(context)?.isCurrent != true) return;
    Navigator.of(context).pop<PersonaSourcesAnswer>((choice: choice));
  }

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final body = publishing
        ? l10n.personaSourcesPublishBody(name)
        : [l10n.personaSourcesPublicBody(name), if (usesPrivateNow) l10n.personaSourcesNow].join(' ');
    return SingleChildScrollView(
      padding: const EdgeInsets.only(top: OmiSpacing.xs, bottom: OmiSpacing.md),
      child: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Text(body, style: OmiType.subhead.copyWith(color: OmiColors.textPrimary)),
          const SizedBox(height: OmiSpacing.lg),
          _Choice(
            icon: Icons.public,
            title: l10n.personaSourcesPublicOnly,
            detail: l10n.personaSourcesPublicOnlyDetail,
          ),
          const SizedBox(height: OmiSpacing.md),
          _Choice(
            icon: Icons.lock_open_outlined,
            title: l10n.personaSourcesAllow,
            detail: l10n.personaSourcesAllowDetail,
          ),
          const SizedBox(height: OmiSpacing.xl),
          OmiButton(
            key: const ValueKey('persona_sources_public_only'),
            label: l10n.personaSourcesPublicOnly,
            expand: true,
            maxLines: null,
            onPressed: () => _answer(context, PersonaSources.publicOnly),
          ),
          const SizedBox(height: OmiSpacing.xs),
          OmiButton.secondary(
            key: const ValueKey('persona_sources_allow'),
            label: l10n.personaSourcesAllow,
            expand: true,
            maxLines: null,
            onPressed: () => _answer(context, PersonaSources.allowed),
          ),
          const SizedBox(height: OmiSpacing.xs),
          OmiButton.tertiary(
            key: const ValueKey('persona_sources_not_now'),
            label: publishing || fromSettings ? l10n.cancel : l10n.notNow,
            expand: true,
            onPressed: () => _answer(context, null),
          ),
          const SizedBox(height: OmiSpacing.xs),
          Text(
            publishing || fromSettings ? l10n.personaSourcesChangeLater : l10n.personaSourcesLater,
            style: OmiType.footnote.copyWith(color: OmiColors.textTertiary),
            textAlign: TextAlign.center,
          ),
        ],
      ),
    );
  }
}

class _Choice extends StatelessWidget {
  const _Choice({required this.icon, required this.title, required this.detail});

  final IconData icon;
  final String title;
  final String detail;

  @override
  Widget build(BuildContext context) {
    return Row(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        ExcludeSemantics(child: Icon(icon, size: 20, color: OmiColors.textPrimary)),
        const SizedBox(width: OmiSpacing.sm),
        Expanded(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(title, style: OmiType.subhead.copyWith(fontWeight: FontWeight.w600)),
              const SizedBox(height: 2),
              Text(detail, style: OmiType.subhead.copyWith(color: OmiColors.textPrimary)),
            ],
          ),
        ),
      ],
    );
  }
}

/// Saves the owner's choice and says how it went. A failure changes nothing and offers Try Again.
Future<bool> savePersonaSources(
  BuildContext context,
  String appId,
  PersonaSources choice, {
  SavePersonaSources save = setPersonaSources,
  VoidCallback? onSaved,
}) async {
  final saved = await save(appId, choice.wireName);
  if (saved) onSaved?.call();
  if (!context.mounted) return saved;
  final l10n = context.l10n;
  if (saved) {
    OmiFeedback.confirm(
      context,
      choice == PersonaSources.publicOnly ? l10n.personaSourcesSavedPublicOnly : l10n.personaSourcesSavedAllowed,
    );
  } else {
    OmiFeedback.error(
      context,
      l10n.settingNotSaved,
      actionLabel: l10n.tryAgain,
      onAction: () {
        if (context.mounted) unawaited(savePersonaSources(context, appId, choice, save: save, onSaved: onSaved));
      },
    );
  }
  return saved;
}

/// Decides whether Home asks: once per account on this install, only for a persona that is public and
/// unanswered. Owning none ends it after one check, so other people's Home makes one request ever.
class PersonaSourcesAsk {
  PersonaSourcesAsk({LoadPersonaSources load = getPersonaSources}) : _load = load;

  static PersonaSourcesAsk instance = PersonaSourcesAsk();

  static const promptId = 'persona-sources';

  static String doneKey(String uid) => 'personaSourcesAsk/v1/done/$uid';

  final LoadPersonaSources _load;
  bool _checking = false;

  bool get isDone {
    final uid = SharedPreferencesUtil().uid;
    return uid.isEmpty || SharedPreferencesUtil().getBool(doneKey(uid));
  }

  void markDone() {
    final uid = SharedPreferencesUtil().uid;
    if (uid.isNotEmpty) SharedPreferencesUtil().saveBool(doneKey(uid), true);
  }

  /// The persona to ask about, or null. A failed check keeps the ask armed for the next open.
  Future<GeneratedPersonaSources?> check() async {
    if (_checking || isDone) return null;
    _checking = true;
    final uid = SharedPreferencesUtil().uid;
    try {
      final personas = await _load();
      if (personas == null || SharedPreferencesUtil().uid != uid) return null;
      final waiting = personas.where((persona) => persona.needsAnswer).firstOrNull;
      if (waiting == null) markDone();
      return waiting;
    } finally {
      _checking = false;
    }
  }

  /// Asks about [persona]. Not Now ends the ask here; a swipe leaves it for a later open. After a
  /// choice the next check looks for another persona.
  Future<void> show(
    BuildContext context,
    GeneratedPersonaSources persona, {
    SavePersonaSources save = setPersonaSources,
  }) async {
    final answer = await showPersonaSourcesSheet(
      context,
      name: persona.name,
      usesPrivateNow: persona.privateSources != PersonaSources.publicOnly.wireName,
    );
    if (answer == null) return;
    final choice = answer.choice;
    if (choice == null) return markDone();
    if (context.mounted) await savePersonaSources(context, persona.id, choice, save: save);
  }
}

/// Settings, Data & Privacy: the owner's public personas and what each may use. Draws nothing for
/// everyone else.
class PersonaSourcesGroup extends StatefulWidget {
  const PersonaSourcesGroup({super.key, this.load = getPersonaSources, this.save = setPersonaSources});

  final LoadPersonaSources load;
  final SavePersonaSources save;

  @override
  State<PersonaSourcesGroup> createState() => _PersonaSourcesGroupState();
}

class _PersonaSourcesGroupState extends State<PersonaSourcesGroup> {
  List<GeneratedPersonaSources> _personas = const [];

  @override
  void initState() {
    super.initState();
    unawaited(_refresh());
  }

  Future<void> _refresh() async {
    final personas = await widget.load();
    if (mounted && personas != null) setState(() => _personas = personas.where((p) => !p.private).toList());
  }

  Future<void> _change(GeneratedPersonaSources persona) async {
    final answer = await showPersonaSourcesSheet(
      context,
      name: persona.name,
      usesPrivateNow: persona.privateSources != PersonaSources.publicOnly.wireName,
      fromSettings: true,
    );
    final choice = answer?.choice;
    if (choice == null || !mounted) return;
    await savePersonaSources(context, persona.id, choice, save: widget.save, onSaved: _refresh);
  }

  String _state(GeneratedPersonaSources persona) {
    final l10n = context.l10n;
    if (persona.privateSources == PersonaSources.publicOnly.wireName) return l10n.personaSourcesStatePublicOnly;
    if (persona.privateSources == PersonaSources.allowed.wireName) return l10n.personaSourcesStateAllowed;
    return l10n.personaSourcesStateUnanswered;
  }

  @override
  Widget build(BuildContext context) {
    if (_personas.isEmpty) return const SizedBox.shrink();
    return Padding(
      padding: const EdgeInsets.only(top: OmiSpacing.xxl),
      child: OmiSettingsGroup(
        header: context.l10n.personaSourcesSetting,
        headerSubtitle: context.l10n.personaSourcesSettingDetail,
        children: [
          for (final persona in _personas)
            OmiSettingsRow(
              key: ValueKey('persona_sources_${persona.id}'),
              leading: const Icon(Icons.face_outlined),
              title: persona.name,
              subtitle: _state(persona),
              onTap: () => _change(persona),
            ),
        ],
      ),
    );
  }
}
