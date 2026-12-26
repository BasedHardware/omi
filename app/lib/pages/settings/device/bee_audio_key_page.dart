import 'dart:async';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/services/devices/bee_key_store.dart';
import 'package:omi/services/devices/connectors/bee_cloud_api.dart';
import 'package:omi/services/devices/connectors/bee_connection.dart';
import 'package:omi/services/devices/connectors/bee_protocol.dart';
import 'package:omi/services/services.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/alerts/app_snackbar.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// Import, replace or remove one Bee bracelet's audio key.
///
/// Bee firmware 0.6.1 and later encrypts its audio with a key that Bee signs
/// for each bracelet. Two ways to get the key:
///   1. Fetch it with your Bee login: a session token plus the recovery
///      passphrase, or plus captured proof/secret. Requests go only to Bee's own
///      hosts (see bee_cloud_api.dart for the exact flow).
///   2. Paste a key you already hold (for example one copied earlier with Copy key).
/// Keys are stored per bracelet, under its Omi device id. Once a bracelet holds
/// a key it refuses a new one, so pasting a key you already use is the quickest
/// when you have it. A bracelet with no key needs the full 108-byte Bee token,
/// which fetching gets for you.
class BeeAudioKeyPage extends StatefulWidget {
  /// The Omi device id of the bracelet this page manages.
  final String deviceId;

  const BeeAudioKeyPage({super.key, required this.deviceId});

  @override
  State<BeeAudioKeyPage> createState() => _BeeAudioKeyPageState();
}

/// Localized text for an encrypted-audio setup result.
String beeEncryptionStatusText(AppLocalizations l10n, BeeEncryptionStatus status) => switch (status) {
      BeeEncryptionStatus.ready => l10n.beeEncryptionReady,
      // Connected and the handshake is running: the same warming-up, no-audio-yet
      // message as awaitingAudio until a frame decrypts.
      BeeEncryptionStatus.connecting => l10n.beeEncryptionAwaitingAudio,
      BeeEncryptionStatus.awaitingAudio || BeeEncryptionStatus.noAudio => l10n.beeEncryptionAwaitingAudio,
      BeeEncryptionStatus.opusNotSupported => l10n.beeEncryptionOpus,
      BeeEncryptionStatus.noSecureIds => l10n.beeEncryptionNoSecureIds,
      BeeEncryptionStatus.sealedNoKey => l10n.beeEncryptionSealedNoKey,
      BeeEncryptionStatus.needsFullToken => l10n.beeEncryptionNeedsFullToken,
      BeeEncryptionStatus.wrongDevice => l10n.beeAudioKeyWrongBracelet,
      BeeEncryptionStatus.installNoReply => l10n.beeEncryptionInstallNoReply,
      BeeEncryptionStatus.installRejected => l10n.beeEncryptionInstallRejected,
      BeeEncryptionStatus.noSessionNonce => l10n.beeEncryptionNoSessionNonce,
      BeeEncryptionStatus.keyDoesNotDecrypt => l10n.beeEncryptionKeyDoesNotDecrypt,
      BeeEncryptionStatus.setupFailed => l10n.beeEncryptionSetupFailed,
      BeeEncryptionStatus.keySaved => l10n.beeAudioKeySaved,
    };

/// Localized text for a failed key fetch.
String beeFetchFailureText(AppLocalizations l10n, BeeFetchFailure failure) => switch (failure) {
      BeeFetchFailure.notConnected => l10n.beeAudioKeyConnectFirst,
      BeeFetchFailure.sessionRejected => l10n.beeFetchSessionRejected,
      BeeFetchFailure.recoveryNotFound => l10n.beeFetchRecoveryNotFound,
      BeeFetchFailure.wrongPassphrase => l10n.beeFetchWrongPassphrase,
      BeeFetchFailure.credentialsRejected => l10n.beeFetchCredentialsRejected,
      BeeFetchFailure.unreadableResponse => l10n.beeFetchUnreadableResponse,
      BeeFetchFailure.wrongDevice => l10n.beeAudioKeyWrongBracelet,
      BeeFetchFailure.network => l10n.beeFetchNetwork,
      BeeFetchFailure.serverError => l10n.beeFetchServerError,
    };

Timer? _beeKeyExpiryTimer;

/// Expire the key even if the page closes. iOS can do this without a paste prompt.
Future<void> copyBeeKey(BuildContext context, String text) async {
  if (Platform.isIOS) {
    await const MethodChannel('com.omi/bee_clipboard').invokeMethod<void>('copy', text);
    if (context.mounted) await OmiClipboard.confirmCopied(context);
    return;
  }
  if (!await OmiClipboard.copy(context, text)) return;
  _beeKeyExpiryTimer?.cancel();
  late final Timer expiry;
  expiry = Timer(const Duration(minutes: 1), () async {
    final current = await Clipboard.getData(Clipboard.kTextPlain);
    if (_beeKeyExpiryTimer != expiry) return;
    _beeKeyExpiryTimer = null;
    // Android may deny clipboard reads while Omi is in the background.
    if (current == null || current.text == text) {
      await Clipboard.setData(const ClipboardData(text: '')); // omi-ux-allow: raw-clipboard -- expire the Bee key
    }
  });
  _beeKeyExpiryTimer = expiry;
}

class _BeeAudioKeyPageState extends State<BeeAudioKeyPage> {
  final _controller = TextEditingController();
  BeeKeyMaterial? _stored;
  bool _loading = true;
  String? _inputError;

  // Account-login fetch: one session token, plus either the recovery
  // passphrase or captured proof/secret. All are secrets, so the fields are
  // obscured, and they are cleared after a fetch.
  final _sessionToken = TextEditingController();
  final _passphrase = TextEditingController();
  final _proof = TextEditingController();
  final _secret = TextEditingController();
  bool _fetching = false;

  String get _deviceId => widget.deviceId;

  @override
  void initState() {
    super.initState();
    _reload();
  }

  @override
  void dispose() {
    _controller.dispose();
    _sessionToken.dispose();
    _passphrase.dispose();
    _proof.dispose();
    _secret.dispose();
    super.dispose();
  }

  bool _blank(TextEditingController c) => c.text.trim().isEmpty;

  /// Run a fetch, store on success, clear the secrets, refresh. Token and
  /// passphrase text stays in these controllers and is never logged. The fetch
  /// itself has a time limit (bee_cloud_api.dart), so the button always comes back.
  Future<void> _runFetch(Future<BeeKeyMaterial> Function() fetch) async {
    final l10n = context.l10n;
    final generation = BeeKeyStore.generation(_deviceId);
    setState(() => _fetching = true);
    try {
      await fetch();
      if (!mounted || BeeKeyStore.generation(_deviceId) != generation) return;
      // Install the freshly saved key on the live link so audio starts now, not
      // only on the bracelet's next connect. Reruns the handshake on the
      // existing connection; never disconnects the band or drops its transport.
      // When the link is down it is a no-op and the next connect installs the
      // saved key, so no path can leave the band stuck off.
      final connection = ServiceManager.instance().device.connectionFor(_deviceId);
      if (connection is BeeDeviceConnection) {
        try {
          await connection.installKeyOnLiveLink();
        } catch (_) {} // omi-ux-allow: silent-catch -- key is saved; the next connect installs it
      }
      if (!mounted) return;
      _sessionToken.clear();
      _passphrase.clear();
      _proof.clear();
      _secret.clear();
      await _reload();
      if (mounted) AppSnackbar.showSnackbarSuccess(l10n.beeAudioKeySaved);
    } on BeeCloudException catch (e) {
      if (mounted) AppSnackbar.showSnackbarError(beeFetchFailureText(l10n, e.reason));
    } catch (_) {
      if (mounted) AppSnackbar.showSnackbarError(l10n.beeAudioKeyFetchFailed);
    } finally {
      if (mounted) setState(() => _fetching = false);
    }
  }

  Widget _secretField(TextEditingController controller, String label) {
    return Padding(
      padding: const EdgeInsets.only(bottom: OmiSpacing.sm),
      child: TextField(
        controller: controller,
        obscureText: true,
        autocorrect: false,
        enableSuggestions: false,
        keyboardType: TextInputType.visiblePassword,
        decoration: InputDecoration(labelText: label, border: const OutlineInputBorder()),
        // The Fetch button enables itself from these fields.
        onChanged: (_) => setState(() {}),
      ),
    );
  }

  Future<void> _reload() async {
    final stored = await BeeKeyStore.load(_deviceId);
    if (!mounted) return;
    setState(() {
      _stored = stored;
      _loading = false;
    });
  }

  Future<void> _save() async {
    final l10n = context.l10n;
    final material = BeeKeyMaterial.parse(_controller.text);
    if (material == null) {
      setState(() => _inputError = l10n.beeAudioKeyInvalid);
      return;
    }
    // A token names the bracelet it was issued for; refuse another bracelet's.
    final secureId = BeeDeviceConnection.secureDeviceIds.value[_deviceId];
    if (secureId != null && material.isForAnotherBracelet(secureId)) {
      setState(() => _inputError = l10n.beeAudioKeyWrongBracelet);
      return;
    }
    try {
      await BeeKeyStore.save(_deviceId, material);
    } catch (_) {
      AppSnackbar.showSnackbarError(l10n.beeAudioKeySaveFailed);
      return;
    }
    _controller.clear();
    setState(() => _inputError = null);
    await _reload();
    AppSnackbar.showSnackbarSuccess(l10n.beeAudioKeySaved);
  }

  Future<void> _remove() async {
    final confirmed = await showOmiConfirm(
      context,
      title: context.l10n.beeAudioKeyRemoveTitle,
      message: context.l10n.beeAudioKeyRemoveBody,
      confirmLabel: context.l10n.beeAudioKeyRemove,
      destructive: true,
    );
    if (!confirmed) return;
    await BeeKeyStore.clear(_deviceId);
    await _reload();
  }

  /// Copies the stored key (hex) so it can be kept and pasted again later, here or
  /// on another phone. The key does not change between fetches, so a saved copy
  /// keeps working (observed, not guaranteed by Bee). The user confirms first,
  /// and the clipboard is cleared after one minute, because other
  /// apps can read it.
  Future<void> _copy() async {
    final stored = _stored;
    if (stored == null) return;
    final confirmed = await showOmiConfirm(
      context,
      title: context.l10n.beeAudioKeyCopyTitle,
      message: context.l10n.beeAudioKeyCopyBody,
      confirmLabel: context.l10n.beeAudioKeyCopy,
    );
    if (!confirmed || !mounted) return;
    await copyBeeKey(context, stored.hex);
  }

  String _storedText(AppLocalizations l10n) {
    final stored = _stored;
    if (stored == null) return l10n.beeAudioKeyStoredNone;
    return stored.isToken ? l10n.beeAudioKeyStoredToken : l10n.beeAudioKeyStoredBareKey;
  }

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    return Scaffold(
      appBar: AppBar(
        leading: const OmiBackButton(),
        title: Text(l10n.beeAudioKeyTitle),
      ),
      body: _loading
          ? const OmiLoadingState()
          : SingleChildScrollView(
              padding: const EdgeInsets.all(OmiSpacing.lg),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(l10n.beeAudioKeyIntro),
                  const SizedBox(height: OmiSpacing.lg),
                  Text(_storedText(l10n), style: Theme.of(context).textTheme.titleSmall),
                  ValueListenableBuilder<Map<String, BeeEncryptionStatus>>(
                    valueListenable: BeeDeviceConnection.encryptionStatus,
                    builder: (context, statuses, _) {
                      final status = statuses[_deviceId];
                      if (status == null) return const SizedBox.shrink();
                      return Padding(
                        padding: const EdgeInsets.only(top: OmiSpacing.xs),
                        child: Text(l10n.beeAudioKeyLastConnection(beeEncryptionStatusText(l10n, status))),
                      );
                    },
                  ),
                  const SizedBox(height: OmiSpacing.lg),
                  ValueListenableBuilder<Map<String, String>>(
                    valueListenable: BeeDeviceConnection.secureDeviceIds,
                    builder: (context, ids, _) => _fetchSection(l10n, ids[_deviceId] != null),
                  ),
                  const SizedBox(height: OmiSpacing.lg),
                  Text(l10n.beeAudioKeyPasteTitle, style: Theme.of(context).textTheme.titleSmall),
                  const SizedBox(height: OmiSpacing.xs),
                  Text(l10n.beeAudioKeyPasteBody),
                  const SizedBox(height: OmiSpacing.md),
                  TextField(
                    controller: _controller,
                    obscureText: true,
                    autocorrect: false,
                    enableSuggestions: false,
                    keyboardType: TextInputType.visiblePassword,
                    decoration: InputDecoration(
                      labelText: l10n.beeAudioKeyPasteLabel,
                      errorText: _inputError,
                      errorMaxLines: 3,
                      border: const OutlineInputBorder(),
                    ),
                  ),
                  const SizedBox(height: OmiSpacing.md),
                  Wrap(
                    spacing: OmiSpacing.md,
                    children: [
                      ElevatedButton(
                        onPressed: _save,
                        child: Text(_stored == null ? l10n.beeAudioKeySave : l10n.beeAudioKeyReplace),
                      ),
                      if (_stored != null) TextButton(onPressed: _copy, child: Text(l10n.beeAudioKeyCopy)),
                      if (_stored != null) TextButton(onPressed: _remove, child: Text(l10n.beeAudioKeyRemove)),
                    ],
                  ),
                ],
              ),
            ),
    );
  }

  /// Fetch with the Bee login: a session token plus either the recovery
  /// passphrase or captured proof/secret. Omi reproduces the Bee app's account
  /// auth against Bee's own hosts and fetches this bracelet's key.
  Widget _fetchSection(AppLocalizations l10n, bool connected) {
    final hasPassphrase = !_blank(_passphrase);
    final hasProofSecret = !_blank(_proof) && !_blank(_secret);
    final canFetch = connected && !_blank(_sessionToken) && (hasPassphrase || hasProofSecret) && !_fetching;
    return Card(
      margin: EdgeInsets.zero,
      child: Padding(
        padding: const EdgeInsets.all(OmiSpacing.md),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(l10n.beeAudioKeyFetchTitle, style: Theme.of(context).textTheme.titleSmall),
            const SizedBox(height: OmiSpacing.xs),
            Text(l10n.beeAudioKeyFetchBody),
            const SizedBox(height: OmiSpacing.md),
            if (!connected)
              Padding(
                padding: const EdgeInsets.only(bottom: OmiSpacing.sm),
                child: Text(l10n.beeAudioKeyConnectFirst),
              ),
            _secretField(_sessionToken, l10n.beeAudioKeySessionTokenLabel),
            _secretField(_passphrase, l10n.beeAudioKeyPassphraseLabel),
            Text(l10n.beeAudioKeyOrProofSecret),
            const SizedBox(height: OmiSpacing.xs),
            _secretField(_proof, l10n.beeAudioKeyProofLabel),
            _secretField(_secret, l10n.beeAudioKeySecretLabel),
            ElevatedButton(
              onPressed: canFetch
                  ? () => _runFetch(() => hasPassphrase
                      ? BeeDeviceConnection.fetchKeyFromBeeAccountWithPassphrase(
                          deviceId: _deviceId,
                          sessionToken: _sessionToken.text,
                          passphrase: _passphrase.text,
                        )
                      : BeeDeviceConnection.fetchKeyFromBeeAccountWithProofSecret(
                          deviceId: _deviceId,
                          sessionToken: _sessionToken.text,
                          proof: _proof.text,
                          secret: _secret.text,
                        ))
                  : null,
              child: Text(_fetching ? l10n.beeAudioKeyFetching : l10n.beeAudioKeyFetchButton),
            ),
          ],
        ),
      ),
    );
  }
}
