// Build a sparse wire copy from confirmed source positions, retaining the complete WAL.
// The backend verifies the reconstructed file digest before ordinary batch admission.
part of 'conversations.dart';

const _fullWalUpload = (descriptor: '', wireBytes: <String, List<int>>{});

typedef _SparseUpload = ({String descriptor, Map<String, List<int>> wireBytes});

Future<_SparseUpload> _prepareSharedReceipt(
    String owner, String? conversation, String? evidence, List<File> files) async {
  if (owner.isEmpty ||
      conversation == null ||
      evidence == null ||
      files.length != 1 ||
      !ReliabilityExperiments.enabled('shared_capture_receipts')) {
    return _fullWalUpload;
  }
  final base = Env.apiBaseUrl;
  try {
    final claims = jsonDecode(evidence)['files'] as List;
    final file = files.single;
    final name = file.uri.pathSegments.last;
    final c = claims.whereType<Map>().where((m) => m['name'] == name).firstOrNull;
    final timestamp = double.tryParse(name.split('_').last.replaceFirst(RegExp(r'\.bin$'), ''));
    if (c == null ||
        c['capture_root'] is! String ||
        c['source_frame_start'] is! int ||
        c['clock_epoch'] is! int ||
        c['frame_count'] is! int ||
        (c['frame_count'] as int) > 16384 ||
        timestamp == null ||
        !timestamp.isFinite) {
      return _fullWalUpload;
    }
    final query = {
      'conversation': conversation,
      'hour': timestamp ~/ 3600,
      'root': c['capture_root'],
      'epoch': c['clock_epoch'],
      'first': c['source_frame_start'],
      'count': c['frame_count']
    };
    bool currentOwner() => SharedPreferencesUtil().uid == owner;
    final response = await executeApi<List>(
      request: ApiRequest(
          url: '${base}v2/capture-receipts',
          method: 'POST',
          headers: const {'Content-Type': 'application/json'},
          body: jsonEncode(query)),
      canSend: currentOwner,
      send: (request) => sendUncaughtApiCall(
          url: request.url,
          method: request.method,
          headers: request.headers,
          body: request.body,
          canSend: currentOwner,
          retries: 0,
          retryServerErrors: false,
          timeout: const Duration(seconds: 3)),
      decode: (body) {
        if (body.length > 8192) throw const FormatException('Oversized capture receipt');
        final reply = jsonDecode(body);
        if (reply case {'version': 1, 'ranges': final List ranges} when ranges.length <= 32) {
          return ranges;
        }
        throw const FormatException('Invalid capture receipt');
      },
    );
    final List matches;
    switch (response) {
      case ApiSuccess(:final data):
        matches = data;
      case ApiFailure():
        return _fullWalUpload;
    }
    if (matches.isEmpty || await file.length() > maxSharedReceiptBytes) return _fullWalUpload;
    final original = await file.readAsBytes();
    final result = await offUiIsolate(
        () => sparseCaptureWire(original, c['source_frame_start'], c['frame_count'], matches),
        size: original.length,
        threshold: 0,
        debugName: 'shared_capture_receipt');
    if (result == null) return _fullWalUpload;
    return (
      descriptor: jsonEncode({...query, 'name': name, 'sha256': result.digest}),
      wireBytes: {file.path: result.bytes}
    );
  } on FormatException {
    return _fullWalUpload;
  } on FileSystemException {
    return _fullWalUpload;
  }
}
