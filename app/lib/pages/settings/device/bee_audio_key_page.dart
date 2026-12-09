import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import 'package:omi/services/devices/bee_key_store.dart';
import 'package:omi/services/devices/connectors/bee_cloud_api.dart';
import 'package:omi/services/devices/connectors/bee_connection.dart';
import 'package:omi/services/devices/connectors/bee_protocol.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/alerts/app_snackbar.dart';

/// Import, replace or remove the Bee bracelet's audio key.
///
/// Bee firmware 0.6.1 and later encrypts its audio with a key that Bee signs
/// for each bracelet. Three ways to get the key:
///   1. Fetch it with your Bee login (session token + recovery passphrase, or
///      session token + captured proof/secret). Recommended.
///   2. Fetch it from Bee's server with captured account headers.
///   3. Paste a key you already hold (for example one copied earlier with Copy key).
/// See bee_cloud_api.dart for what each credential is and the exact requests.
/// Once a bracelet holds a key it refuses a new one, so pasting a key you
/// already use is the quickest when you have it. A bracelet with no key needs
/// the full 108-byte Bee token, which fetching gets for you.
class BeeAudioKeyPage extends StatefulWidget {
  const BeeAudioKeyPage({super.key});

  @override
  State<BeeAudioKeyPage> createState() => _BeeAudioKeyPageState();
}

class _BeeAudioKeyPageState extends State<BeeAudioKeyPage> {
  final _controller = TextEditingController();
  BeeKeyMaterial? _stored;
  bool _loading = true;
  String? _inputError;

  // Account-login fetch (the main path): one durable session token, plus either
  // the recovery passphrase or captured proof/secret.
  final _sessionToken = TextEditingController();
  final _passphrase = TextEditingController();
  final _acctProof = TextEditingController();
  final _acctSecret = TextEditingController();
  // Server fetch: captured account headers sent straight to /ble/secure-key.
  final _serverHost = TextEditingController(text: BeeAccountAuth.apiHostCandidates.first);
  final _serverProof = TextEditingController();
  final _serverSecret = TextEditingController();
  final _serverToken = TextEditingController();
  bool _fetching = false;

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
    _acctProof.dispose();
    _acctSecret.dispose();
    _serverHost.dispose();
    _serverProof.dispose();
    _serverSecret.dispose();
    _serverToken.dispose();
    super.dispose();
  }

  bool _blank(TextEditingController c) => c.text.trim().isEmpty;

  /// Run a fetch, store on success, clear the secrets, refresh. All token and
  /// passphrase text stays in these controllers and secure storage; never logged.
  Future<void> _runFetch(Future<BeeKeyMaterial> Function() fetch) async {
    setState(() => _fetching = true);
    try {
      final material = await fetch();
      _sessionToken.clear();
      _passphrase.clear();
      _acctProof.clear();
      _acctSecret.clear();
      _serverProof.clear();
      _serverSecret.clear();
      _serverToken.clear();
      await _reload();
      AppSnackbar.showSnackbarSuccess('Fetched ${material.description}. Reconnect the bracelet to use it.');
    } on BeeCloudException catch (e) {
      AppSnackbar.showSnackbarError(e.message);
    } catch (e) {
      AppSnackbar.showSnackbarError('Key fetch failed: $e');
    } finally {
      if (mounted) setState(() => _fetching = false);
    }
  }

  Widget _fetchField(TextEditingController controller, String label, {int maxLines = 1}) {
    return Padding(
      padding: const EdgeInsets.only(bottom: OmiSpacing.sm),
      child: TextField(
        controller: controller,
        minLines: 1,
        maxLines: maxLines,
        autocorrect: false,
        enableSuggestions: false,
        keyboardType: TextInputType.visiblePassword,
        decoration: InputDecoration(labelText: label, border: const OutlineInputBorder()),
        // The Fetch buttons enable themselves from these fields.
        onChanged: (_) => setState(() {}),
      ),
    );
  }

  Future<void> _reload() async {
    final stored = await BeeKeyStore.load();
    if (!mounted) return;
    setState(() {
      _stored = stored;
      _loading = false;
    });
  }

  Future<void> _save() async {
    final material = BeeKeyMaterial.parse(_controller.text);
    if (material == null) {
      setState(
          () => _inputError = 'Expected a 16-byte key or a Bee key token of 28 bytes or more (108 for a full token), '
              'as hex or base64.');
      return;
    }
    try {
      await BeeKeyStore.save(material);
    } catch (e) {
      AppSnackbar.showSnackbarError('Could not save the key: $e');
      return;
    }
    _controller.clear();
    setState(() => _inputError = null);
    await _reload();
    AppSnackbar.showSnackbarSuccess('Saved ${material.description}. Disconnect and reconnect the bracelet to use it.');
  }

  Future<void> _remove() async {
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (dialogContext) => AlertDialog(
        title: const Text('Remove the Bee audio key?'),
        content: const Text('Omi will no longer be able to decrypt audio from this bracelet until you import the key '
            'again. This does not change the key stored on the bracelet. Copy the key first if you want to keep it.'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(dialogContext, false), child: const Text('Cancel')),
          TextButton(onPressed: () => Navigator.pop(dialogContext, true), child: const Text('Remove')),
        ],
      ),
    );
    if (confirmed != true) return;
    await BeeKeyStore.clear();
    await _reload();
  }

  /// Copies the stored key (hex) so it can be kept and pasted again later, here or
  /// on another phone. The key does not change between fetches, so a saved copy
  /// keeps working (observed, not guaranteed by Bee).
  Future<void> _copy() async {
    final stored = _stored;
    if (stored == null) return;
    await Clipboard.setData(ClipboardData(text: stored.hex));
    AppSnackbar.showSnackbarSuccess('Copied the ${stored.description}. Keep it somewhere private.');
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(
        leading: const OmiBackButton(),
        title: const Text('Bee audio key'),
      ),
      body: _loading
          ? const OmiLoadingState()
          : SingleChildScrollView(
              padding: const EdgeInsets.all(OmiSpacing.lg),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  const Text(
                    'Bee firmware 0.6.1 and later encrypts audio. Omi decrypts it on this phone with your '
                    'bracelet\'s key. A bracelet that already has a key will not accept a new one, so Omi needs '
                    'the key the bracelet already uses. Fetch it below with your Bee login, or paste it if you have '
                    'it. A bracelet with no key needs the full 108-byte Bee key token, which Omi installs on the '
                    'next connection. A key only needs to be fetched once and can be reused after that.',
                  ),
                  const SizedBox(height: OmiSpacing.lg),
                  Text('Stored: ${_stored?.description ?? 'none'}', style: Theme.of(context).textTheme.titleSmall),
                  ValueListenableBuilder<String?>(
                    valueListenable: BeeDeviceConnection.encryptionStatus,
                    builder: (context, status, _) => status == null
                        ? const SizedBox.shrink()
                        : Padding(
                            padding: const EdgeInsets.only(top: OmiSpacing.xs),
                            child: Text('Last connection: $status'),
                          ),
                  ),
                  const SizedBox(height: OmiSpacing.lg),
                  ValueListenableBuilder<String?>(
                    valueListenable: BeeDeviceConnection.secureDeviceIdHex,
                    builder: (context, deviceId, _) {
                      final connected = deviceId != null && deviceId.isNotEmpty;
                      return Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          _accountFetchSection(connected, deviceId),
                          _serverFetchSection(connected),
                        ],
                      );
                    },
                  ),
                  const SizedBox(height: OmiSpacing.lg),
                  Text('Paste a key you already have', style: Theme.of(context).textTheme.titleSmall),
                  const SizedBox(height: OmiSpacing.xs),
                  const Text(
                    'If you already hold the key (for example one you copied earlier), paste it here. '
                    'The 16-byte AES key, or the full 108-byte Bee token (AES key = bytes 12 to 27). A whole '
                    '0xC018 frame is fine; the leading 18 C0 is dropped for you.',
                  ),
                  const SizedBox(height: OmiSpacing.md),
                  TextField(
                    controller: _controller,
                    minLines: 3,
                    maxLines: 6,
                    autocorrect: false,
                    enableSuggestions: false,
                    keyboardType: TextInputType.visiblePassword,
                    decoration: InputDecoration(
                      labelText: 'Key or key token (hex or base64)',
                      errorText: _inputError,
                      errorMaxLines: 3,
                      border: const OutlineInputBorder(),
                    ),
                  ),
                  const SizedBox(height: OmiSpacing.md),
                  Row(
                    children: [
                      ElevatedButton(onPressed: _save, child: Text(_stored == null ? 'Save key' : 'Replace key')),
                      const SizedBox(width: OmiSpacing.md),
                      if (_stored != null) TextButton(onPressed: _copy, child: const Text('Copy key')),
                      if (_stored != null) TextButton(onPressed: _remove, child: const Text('Remove key')),
                    ],
                  ),
                ],
              ),
            ),
    );
  }

  /// The main path: a durable session token
  /// plus either the recovery passphrase (Option A) or captured proof/secret
  /// (Option B). Omi reproduces the Bee app's account auth and fetches the key.
  Widget _accountFetchSection(bool connected, String? deviceId) {
    final hasPassphrase = !_blank(_passphrase);
    final hasProofSecret = !_blank(_acctProof) && !_blank(_acctSecret);
    final canFetch = connected && !_blank(_sessionToken) && (hasPassphrase || hasProofSecret) && !_fetching;
    return Card(
      margin: EdgeInsets.zero,
      child: ExpansionTile(
        initiallyExpanded: true,
        tilePadding: const EdgeInsets.symmetric(horizontal: OmiSpacing.md),
        childrenPadding: const EdgeInsets.fromLTRB(OmiSpacing.md, 0, OmiSpacing.md, OmiSpacing.md),
        title: const Text('Fetch key with your Bee login'),
        subtitle: const Text('Recommended'),
        children: [
          const Text(
            'Omi makes the same call the Bee app does. Paste your session token (the x-bee-token header from a Bee '
            'app request), then your recovery passphrase, and tap Fetch. They are sent only to Bee\'s servers and are '
            'not saved; only the fetched key is kept, in this phone\'s secure storage.',
          ),
          const SizedBox(height: OmiSpacing.md),
          if (!connected)
            const Padding(
              padding: EdgeInsets.only(bottom: OmiSpacing.sm),
              child: Text('Connect the bracelet first so Omi knows its device id.'),
            )
          else
            Padding(
              padding: const EdgeInsets.only(bottom: OmiSpacing.sm),
              child: Text('Bracelet device ${deviceId!.substring(0, deviceId.length < 8 ? deviceId.length : 8)}'),
            ),
          _fetchField(_sessionToken, 'x-bee-token (session token)', maxLines: 2),
          const Text('Option A: recovery passphrase'),
          const SizedBox(height: OmiSpacing.xs),
          _fetchField(_passphrase, 'Recovery passphrase (your words)', maxLines: 2),
          const Text('Option B: paste proof + secret from the same request'),
          const SizedBox(height: OmiSpacing.xs),
          _fetchField(_acctProof, 'x-bee-proof'),
          _fetchField(_acctSecret, 'x-bee-secret'),
          Align(
            alignment: Alignment.centerLeft,
            child: ElevatedButton(
              onPressed: canFetch
                  ? () => _runFetch(() => hasPassphrase
                      ? BeeDeviceConnection.fetchKeyFromBeeAccountWithPassphrase(
                          sessionToken: _sessionToken.text,
                          passphrase: _passphrase.text,
                        )
                      : BeeDeviceConnection.fetchKeyFromBeeAccountWithProofSecret(
                          sessionToken: _sessionToken.text,
                          proof: _acctProof.text,
                          secret: _acctSecret.text,
                        ))
                  : null,
              child: _fetching ? const Text('Fetching...') : const Text('Fetch key with my Bee login'),
            ),
          ),
        ],
      ),
    );
  }

  /// Captured account headers sent straight
  /// to /ble/secure-key, no recovery passphrase.
  Widget _serverFetchSection(bool connected) {
    final canFetch =
        connected && !_blank(_serverProof) && !_blank(_serverSecret) && !_blank(_serverToken) && !_fetching;
    return Card(
      margin: const EdgeInsets.only(top: OmiSpacing.md),
      child: ExpansionTile(
        tilePadding: const EdgeInsets.symmetric(horizontal: OmiSpacing.md),
        childrenPadding: const EdgeInsets.fromLTRB(OmiSpacing.md, 0, OmiSpacing.md, OmiSpacing.md),
        title: const Text('Fetch key from Bee server'),
        subtitle: const Text('Advanced: captured proof, secret and session token'),
        children: [
          const Text(
            'Omi calls Bee\'s /ble/secure-key as the app would. Paste the three auth values from any Bee request: '
            'x-bee-proof, x-bee-secret, and your session token (an x-bee-ephemeral-token, or an Authorization Bearer '
            'token). They are sent only to Bee\'s servers and are not saved.',
          ),
          const SizedBox(height: OmiSpacing.md),
          _fetchField(_serverHost, 'API host'),
          _fetchField(_serverProof, 'x-bee-proof'),
          _fetchField(_serverSecret, 'x-bee-secret'),
          _fetchField(_serverToken, 'Session token (ephemeral or Bearer ...)', maxLines: 2),
          Align(
            alignment: Alignment.centerLeft,
            child: ElevatedButton(
              onPressed: canFetch
                  ? () => _runFetch(() => BeeDeviceConnection.fetchKeyFromBeeServer(
                        host: _serverHost.text,
                        proof: _serverProof.text,
                        secret: _serverSecret.text,
                        sessionToken: _serverToken.text,
                      ))
                  : null,
              child: _fetching ? const Text('Fetching...') : const Text('Fetch key from Bee'),
            ),
          ),
        ],
      ),
    );
  }
}
