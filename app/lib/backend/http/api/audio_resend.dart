// The server asks for the sound of recordings whose text it already has: GET names stretches of time, POST sends the
// phone's own files for one, POST held says how much of a page is still here. Never an upload of a new recording, and
// no answer lets the phone delete a copy. Behind `audio_resend`; a server without it, or with it off, answers 404.
import 'dart:convert';
import 'dart:io';

import 'package:http/http.dart' as http;
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/http/shared.dart';
import 'package:omi/env/env.dart';

/// One stretch the server asks for, in seconds since the epoch.
typedef AudioResendWindow = ({String id, double start, double end});
typedef AudioResendPage = ({List<AudioResendWindow> windows, int? next});

/// [done]: stored, or no longer needed. [unproven]: these files do not hold the sound. [later]: ask another day.
enum AudioResendAnswer { done, unproven, later }

typedef AudioResendUpload = Future<http.Response> Function(
    String url, List<File> files, bool Function() current, Future<void> abort);

class AudioResendApi {
  const AudioResendApi({ApiSend? send, AudioResendUpload upload = _upload})
      : _send = send,
        _uploadFiles = upload;

  final ApiSend? _send;
  final AudioResendUpload _uploadFiles;

  static String get _url => '${Env.apiBaseUrl}v2/sync-local-files/audio-resend';

  Future<ApiResult<AudioResendPage>> list(int page, bool Function() current) => executeApi(
        request: ApiRequest(url: '$_url?page=$page', method: 'GET'),
        decode: _decodePage,
        canSend: current,
        send: _send,
      );

  /// Two numbers: how many stretches of [page] the phone has sound for, and how many seconds of them.
  Future<ApiResult<void>> held(int page, int windows, int seconds, bool Function() current) => executeApi(
        request: ApiRequest(
          url: '$_url/$page/held',
          method: 'POST',
          headers: const {'Content-Type': 'application/json'},
          body: jsonEncode({'windows': windows, 'seconds': seconds}),
        ),
        decode: (_) {},
        canSend: current,
        send: _send,
      );

  /// Ends once the files are no longer read, also when [abort] completes on the way.
  Future<ApiResult<AudioResendAnswer>> send(
          String window, List<File> files, bool Function() current, Future<void> abort) =>
      executeApi(
        request: ApiRequest(url: '$_url/$window', method: 'POST'),
        decode: _decodeAnswer,
        canSend: current,
        send: (request) => _uploadFiles(request.url, files, current, abort),
      );

  static Future<http.Response> _upload(String url, List<File> files, bool Function() current, Future<void> abort) =>
      makeMultipartApiCall(
        url: url,
        files: files,
        abortTrigger: abort,
        // The token is read before the body is built. Another account's token must never carry these files.
        headersAtSend: () => current() ? const {} : throw http.ClientException('Account changed'),
      );
}

AudioResendPage _decodePage(String body) {
  final decoded = jsonDecode(body);
  if (decoded case {'windows': final List<Object?> rows}) {
    return (
      windows: [
        for (final row in rows)
          if (row case {'id': final String id, 'start': final num start, 'end': final num end})
            (id: id, start: start.toDouble(), end: end.toDouble())
          else
            throw const FormatException('audio resend window'),
      ],
      next: decoded['next_page'] is int ? decoded['next_page'] as int : null,
    );
  }
  throw const FormatException('audio resend page');
}

AudioResendAnswer _decodeAnswer(String body) => switch (jsonDecode(body)) {
      {'result': 'stored' || 'not_needed'} => AudioResendAnswer.done,
      {'result': 'unproven'} => AudioResendAnswer.unproven,
      {'result': 'later'} => AudioResendAnswer.later,
      _ => throw const FormatException('audio resend answer'),
    };
