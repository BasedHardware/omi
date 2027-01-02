import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:flutter/foundation.dart' show visibleForTesting;
import 'package:web_socket_channel/io.dart';
import 'package:web_socket_channel/web_socket_channel.dart';

import 'package:omi/models/stt_response_schema.dart';
import 'package:omi/models/stt_result.dart';
import 'package:omi/services/custom_stt_log_service.dart';
import 'package:omi/services/sockets/pure_socket.dart';
import 'package:omi/utils/audio/audio_transcoder.dart';
import 'package:omi/utils/debug_log_manager.dart';
import 'package:omi/utils/debugging/non_fatal_reporter.dart';
import 'package:omi/utils/logger.dart';

/// A streaming STT socket that can carry JSON control messages between audio frames.
abstract interface class ProviderControlSocket {
  bool sendControl(Map<String, dynamic> message);
}

/// Opens the WebSocket for a streaming STT socket. Tests inject a fake channel.
typedef StreamingSttChannelFactory = WebSocketChannel Function(String url, Map<String, String> headers);

WebSocketChannel _connectIoChannel(String url, Map<String, String> headers) {
  return IOWebSocketChannel.connect(
    url,
    headers: headers,
    pingInterval: const Duration(seconds: 20),
    connectTimeout: const Duration(seconds: 15),
  );
}

// A disconnect and a late handshake can retire the same channel. Keep the
// close marker on the channel without retaining retired connections.
final _closeRequested = Expando<bool>();

/// Close [channel] without letting a sync throw or async close error escape.
void _closeChannelQuietly(WebSocketChannel? channel) {
  if (channel == null || _closeRequested[channel] == true) return;
  _closeRequested[channel] = true;
  try {
    unawaited(channel.sink.close().then((_) {}, onError: (Object _) {}));
  } catch (_) {}
}

/// Configuration for streaming STT WebSocket connections
class StreamingSttConfig {
  final String url;
  final Map<String, String> headers;
  final SttResponseSchema responseSchema;
  final IAudioTranscoder? transcoder;
  final String serviceId;
  final int minBytesBeforeSend;
  final bool sendKeepAlive;
  final Duration keepAliveInterval;

  const StreamingSttConfig({
    required this.url,
    this.headers = const {},
    required this.responseSchema,
    this.transcoder,
    this.serviceId = 'streaming-stt',
    this.minBytesBeforeSend = 0,
    this.sendKeepAlive = false,
    this.keepAliveInterval = const Duration(seconds: 10),
  });

  /// Alias for backward compatibility
  String get wsUrl => url;

  /// Factory for generic schema-based streaming WebSocket
  factory StreamingSttConfig.schemaBased({
    required String wsUrl,
    required SttResponseSchema schema,
    Map<String, String> headers = const {},
    IAudioTranscoder? transcoder,
    String serviceId = 'custom-streaming',
    int minBytesBeforeSend = 0,
    bool sendKeepAlive = false,
    Duration keepAliveInterval = const Duration(seconds: 10),
  }) {
    return StreamingSttConfig(
      url: wsUrl,
      headers: headers,
      responseSchema: schema,
      transcoder: transcoder,
      serviceId: serviceId,
      minBytesBeforeSend: minBytesBeforeSend,
      sendKeepAlive: sendKeepAlive,
      keepAliveInterval: keepAliveInterval,
    );
  }
}

/// Bounds of one transcription delta on the audio timeline, in seconds.
class SttSegmentBounds {
  final double start;
  final double end;

  const SttSegmentBounds(this.start, this.end);
}

/// Timeline of the audio a streaming provider has actually been given.
///
/// Providers that stream incremental transcription deltas (Gemini Live's
/// `inputTranscription`) emit as many deltas as they like per utterance, so the
/// delta count says nothing about elapsed audio. Stamping deltas with a fixed
/// stride therefore drifts arbitrarily far ahead of the recording. Counting the
/// PCM actually sent keeps every delta anchored to the audio it came from.
class SttAudioTimeline {
  final int sampleRate;
  final int bytesPerSample;

  double _audioSeconds = 0;
  double _lastSegmentEnd = 0;

  SttAudioTimeline({required this.sampleRate, this.bytesPerSample = 2});

  /// Seconds of audio handed to the provider so far.
  double get audioSeconds => _audioSeconds;

  /// Account for PCM forwarded to the provider.
  void addPcm(int byteLength) {
    if (byteLength <= 0 || sampleRate <= 0 || bytesPerSample <= 0) {
      return;
    }
    _audioSeconds += byteLength / (sampleRate * bytesPerSample);
  }

  /// Bounds for the next delta: the audio consumed since the previous one.
  ///
  /// A delta that arrives before any new audio (a correction of what was
  /// already transcribed) collapses onto the previous end instead of inventing
  /// time, so the timeline never runs ahead of the recording.
  SttSegmentBounds nextSegment() {
    final start = _lastSegmentEnd;
    final end = _audioSeconds > start ? _audioSeconds : start;
    _lastSegmentEnd = end;
    return SttSegmentBounds(start, end);
  }

  /// Drop back to an empty timeline for a fresh session.
  void reset() {
    _audioSeconds = 0;
    _lastSegmentEnd = 0;
  }
}

/// Gemini Live streaming socket with setup message and base64 audio encoding
class GeminiStreamingSttSocket implements IPureSocket {
  WebSocketChannel? _channel;
  int _generation = 0;

  final String apiKey;
  final String model;
  final String language;
  final int sampleRate;
  final IAudioTranscoder? transcoder;

  PureSocketStatus _status = PureSocketStatus.notConnected;
  @override
  PureSocketStatus get status => _status;

  IPureSocketListener? _listener;

  late final SttAudioTimeline _timeline = SttAudioTimeline(sampleRate: sampleRate);
  bool _setupSent = false;

  final List<Uint8List> _frameBuffer = [];
  int _bufferedBytes = 0;
  static const int _minBytesBeforeSend = 16000;

  final StreamingSttChannelFactory _channelFactory;

  GeminiStreamingSttSocket({
    required this.apiKey,
    this.model = 'gemini-2.5-flash-native-audio-preview-12-2025',
    this.language = 'en',
    this.sampleRate = 16000,
    this.transcoder,
    @visibleForTesting StreamingSttChannelFactory? channelFactory,
  }) : _channelFactory = channelFactory ?? _connectIoChannel;

  @override
  void setListener(IPureSocketListener listener) {
    _listener = listener;
  }

  String get _wsUrl =>
      'wss://generativelanguage.googleapis.com/ws/google.ai.generativelanguage.v1alpha.GenerativeService.BidiGenerateContent?key=$apiKey';

  @override
  Future<bool> connect() async {
    if (_status == PureSocketStatus.connecting || _status == PureSocketStatus.connected) {
      return false;
    }

    CustomSttLogService.instance.info('GeminiStreaming', 'Connecting...');
    _status = PureSocketStatus.connecting;

    final generation = ++_generation;
    WebSocketChannel? attemptedChannel;
    try {
      final channel = _channel = _channelFactory(_wsUrl, const {});
      attemptedChannel = channel;
      await channel.ready;
      if (generation != _generation) {
        _closeChannelQuietly(channel);
        return false;
      }

      // Send setup before listening: without it every send() is dropped, so a
      // failed setup must not report the socket as connected. The stream
      // buffers until listened, so nothing is lost by listening after.
      _setupSent = false;
      if (!_sendSetupMessage()) {
        _closeChannelQuietly(_channel);
        _channel = null;
        _status = PureSocketStatus.notConnected;
        DebugLogManager.logWarning('gemini_streaming_setup_failed', {'model': model});
        return false;
      }

      _status = PureSocketStatus.connected;
      DebugLogManager.logEvent('gemini_streaming_connected', {
        'model': model,
        'language': language,
        'sample_rate': sampleRate,
      });

      channel.stream.listen(
        (message) {
          if (generation == _generation) _handleMessage(message);
        },
        onError: (err, trace) {
          if (generation == _generation) onError(err, trace);
        },
        onDone: () {
          if (generation == _generation) onClosed(channel.closeCode);
        },
        cancelOnError: true,
      );

      onConnected();
      return true;
    } on TimeoutException {
      CustomSttLogService.instance.error('GeminiStreaming', 'timeout');
      DebugLogManager.logWarning('gemini_streaming_connect_timeout', {'error': 'timeout'});
    } on SocketException {
      CustomSttLogService.instance.error('GeminiStreaming', 'socket');
      DebugLogManager.logWarning('gemini_streaming_socket_error', {'error': 'socket'});
    } on WebSocketChannelException {
      CustomSttLogService.instance.error('GeminiStreaming', 'websocket');
      DebugLogManager.logWarning('gemini_streaming_websocket_error', {'error': 'websocket'});
    } catch (_) {
      CustomSttLogService.instance.error('GeminiStreaming', 'connect');
      DebugLogManager.logWarning('gemini_streaming_connect_error', {'error': 'connect'});
    }

    if (generation == _generation) {
      _generation++;
      if (identical(_channel, attemptedChannel)) _channel = null;
      _status = PureSocketStatus.notConnected;
    }
    _closeChannelQuietly(attemptedChannel);
    return false;
  }

  /// Returns whether the setup message reached the sink.
  bool _sendSetupMessage() {
    if (_setupSent) return true;

    final setupMessage = {
      'setup': {
        'model': 'models/$model',
        'generationConfig': {
          'responseModalities': ['AUDIO'],
        },
        'inputAudioTranscription': {},
      },
    };

    try {
      _channel!.sink.add(jsonEncode(setupMessage));
      _setupSent = true;
      CustomSttLogService.instance.info('GeminiStreaming', 'Setup message sent');
      return true;
    } catch (e) {
      CustomSttLogService.instance.error('GeminiStreaming', 'Failed to send setup: $e');
      return false;
    }
  }

  void _handleMessage(dynamic message) {
    String messageStr;
    if (message is String) {
      messageStr = message;
    } else if (message is List<int>) {
      // Binary WebSocket frame - decode as UTF-8
      try {
        messageStr = utf8.decode(message);
      } catch (e) {
        Logger.debug("[GeminiStreaming] Failed to decode binary message: $e");
        return;
      }
    } else {
      Logger.debug("[GeminiStreaming] Unsupported message type: ${message.runtimeType}");
      return;
    }

    try {
      final json = jsonDecode(messageStr);

      if (json.containsKey('setupComplete')) {
        CustomSttLogService.instance.info('GeminiStreaming', 'Setup complete');
        return;
      }

      if (json.containsKey('toolCall')) {
        return;
      }

      // Handle server content with inputTranscription
      final serverContent = json['serverContent'];
      if (serverContent == null) return;

      // Check for turn complete
      if (serverContent['turnComplete'] == true) {
        CustomSttLogService.instance.info('GeminiStreaming', 'Turn complete');
        return;
      }

      // Extract input transcription (the new response format)
      final inputTranscription = serverContent['inputTranscription'];
      String? text;
      if (inputTranscription != null) {
        text = inputTranscription['text'] as String?;
      }

      if (text != null && text.trim().isNotEmpty) {
        final bounds = _timeline.nextSegment();
        final segment = {
          'text': text.trim(),
          'speaker': 'SPEAKER_0',
          'speaker_id': 0,
          'is_user': false,
          'start': bounds.start,
          'end': bounds.end,
          'person_id': null,
        };

        onMessage(jsonEncode([segment]));
      }
    } catch (e, trace) {
      // A FormatException quotes the frame: log only its type and the frame length.
      CustomSttLogService.instance.error('GeminiStreaming', 'parse_error (length=${messageStr.length})');
      Logger.handle(crashDiagnostic(e), trace, message: 'GeminiStreaming parse error');
    }
  }

  @override
  void send(dynamic message) {
    if (_status != PureSocketStatus.connected || _channel == null || !_setupSent) {
      return;
    }

    Uint8List audioData;
    if (message is Uint8List) {
      audioData = message;
    } else if (message is List<int>) {
      audioData = Uint8List.fromList(message);
    } else {
      CustomSttLogService.instance.warning('GeminiStreaming', 'Unsupported message type: ${message.runtimeType}');
      return;
    }

    _frameBuffer.add(audioData);
    _bufferedBytes += audioData.length;

    if (_bufferedBytes < _minBytesBeforeSend) {
      return;
    }

    Uint8List pcmData;
    if (transcoder != null) {
      // Transcode individual frames (important for Opus which needs frame boundaries)
      try {
        pcmData = transcoder!.transcodeFrames(_frameBuffer);
      } catch (e) {
        CustomSttLogService.instance.error('GeminiStreaming', 'Transcode error: $e');
        _frameBuffer.clear();
        _bufferedBytes = 0;
        return;
      }
    } else {
      // Only combine if no transcoding needed (raw PCM)
      pcmData = Uint8List(_bufferedBytes);
      int offset = 0;
      for (final frame in _frameBuffer) {
        pcmData.setRange(offset, offset + frame.length, frame);
        offset += frame.length;
      }
    }
    _frameBuffer.clear();
    _bufferedBytes = 0;

    final realtimeInput = {
      'realtimeInput': {
        'mediaChunks': [
          {'mimeType': 'audio/pcm;rate=$sampleRate', 'data': base64Encode(pcmData)},
        ],
      },
    };

    try {
      _channel!.sink.add(jsonEncode(realtimeInput));
      _timeline.addPcm(pcmData.length);
    } catch (e) {
      CustomSttLogService.instance.error('GeminiStreaming', 'Send error: $e');
    }
  }

  @override
  Future disconnect() async {
    final generation = _generation;
    final channel = _channel;
    if (channel == null) return;
    if (_bufferedBytes > 0 && _status == PureSocketStatus.connected) {
      final combined = Uint8List(_bufferedBytes);
      int offset = 0;
      for (final frame in _frameBuffer) {
        combined.setRange(offset, offset + frame.length, frame);
        offset += frame.length;
      }
      _frameBuffer.clear();
      _bufferedBytes = 0;

      Uint8List? pcmData = combined;
      if (transcoder != null) {
        try {
          pcmData = transcoder!.transcodeFrames([combined]);
        } catch (e) {
          // Don't ship un-transcoded bytes tagged as PCM — that produces a corrupted stream.
          // Skip only the tail send; teardown below must still run.
          CustomSttLogService.instance.error('GeminiStreaming', 'Transcode error (flush): $e');
          pcmData = null;
        }
      }

      if (pcmData != null) {
        final realtimeInput = {
          'realtimeInput': {
            'mediaChunks': [
              {'mimeType': 'audio/pcm;rate=$sampleRate', 'data': base64Encode(pcmData)},
            ],
          },
        };

        try {
          _channel!.sink.add(jsonEncode(realtimeInput));
          _timeline.addPcm(pcmData.length);
        } catch (_) {}
      }
    }

    await Future.delayed(const Duration(milliseconds: 500));

    if (generation != _generation) return;
    _closeChannelQuietly(channel);
    CustomSttLogService.instance.info('GeminiStreaming', 'Disconnected');
    onClosed();
  }

  @override
  Future stop() async {
    DebugLogManager.logEvent('gemini_streaming_stopping', {});
    await disconnect();
  }

  @override
  void onConnected() {
    CustomSttLogService.instance.info('GeminiStreaming', 'Connected');
    _listener?.onConnected();
  }

  @override
  void onMessage(dynamic message) {
    _listener?.onMessage(message);
  }

  @override
  void onClosed([int? closeCode]) {
    if (_channel == null) return;
    _generation++;
    _channel = null;
    _status = PureSocketStatus.disconnected;
    _setupSent = false;
    _frameBuffer.clear();
    _bufferedBytes = 0;
    _timeline.reset();
    CustomSttLogService.instance.warning('GeminiStreaming', 'Closed with code: $closeCode');
    DebugLogManager.logEvent('gemini_streaming_closed', {'close_code': closeCode ?? -1});
    _listener?.onClosed(closeCode);
  }

  @override
  void onError(Object err, StackTrace trace) {
    _generation++;
    _timeline.reset();
    CustomSttLogService.instance.error('GeminiStreaming', 'Error: $err');
    DebugLogManager.logError(err, trace, 'gemini_streaming_error');
    // cancelOnError means onDone never fires after a stream error, so tear the
    // dead socket down here; otherwise it stays `connected` and is reused.
    _status = PureSocketStatus.disconnected;
    _setupSent = false;
    _frameBuffer.clear();
    _bufferedBytes = 0;
    _closeChannelQuietly(_channel);
    _channel = null;
    _listener?.onError(err, trace);
  }
}

/// Streaming STT socket that sends audio immediately and receives transcripts in real-time
class PureStreamingSttSocket implements IPureSocket, ProviderControlSocket {
  Timer? _keepAliveTimer;

  WebSocketChannel? _channel;
  int _generation = 0;

  final StreamingSttConfig config;

  PureSocketStatus _status = PureSocketStatus.notConnected;
  @override
  PureSocketStatus get status => _status;

  IPureSocketListener? _listener;

  // Buffer for accumulating small frames before sending
  final List<Uint8List> _frameBuffer = [];
  int _bufferedBytes = 0;

  final StreamingSttChannelFactory _channelFactory;

  PureStreamingSttSocket({required this.config, @visibleForTesting StreamingSttChannelFactory? channelFactory})
      : _channelFactory = channelFactory ?? _connectIoChannel;

  @override
  void setListener(IPureSocketListener listener) {
    _listener = listener;
  }

  @override
  Future<bool> connect() async {
    if (_status == PureSocketStatus.connecting || _status == PureSocketStatus.connected) {
      return false;
    }

    CustomSttLogService.instance.info(config.serviceId, 'Connecting...');
    _status = PureSocketStatus.connecting;

    final generation = ++_generation;
    WebSocketChannel? attemptedChannel;
    try {
      final channel = _channel = _channelFactory(config.url, config.headers);
      attemptedChannel = channel;
      await channel.ready;
      if (generation != _generation) {
        _closeChannelQuietly(channel);
        return false;
      }

      _status = PureSocketStatus.connected;
      DebugLogManager.logEvent('streaming_stt_connected', {'service_id': config.serviceId, 'url': config.url});
      onConnected();

      channel.stream.listen(
        (message) {
          if (generation == _generation) _handleMessage(message);
        },
        onError: (err, trace) {
          if (generation == _generation) onError(err, trace);
        },
        onDone: () {
          if (generation == _generation) onClosed(channel.closeCode);
        },
        cancelOnError: true,
      );

      _startKeepAlive();

      return true;
    } on TimeoutException {
      CustomSttLogService.instance.error(config.serviceId, 'timeout');
      DebugLogManager.logWarning('streaming_stt_connect_timeout', {'service_id': config.serviceId, 'error': 'timeout'});
    } on SocketException {
      CustomSttLogService.instance.error(config.serviceId, 'socket');
      DebugLogManager.logWarning('streaming_stt_socket_error', {'service_id': config.serviceId, 'error': 'socket'});
    } on WebSocketChannelException {
      CustomSttLogService.instance.error(config.serviceId, 'websocket');
      DebugLogManager.logWarning(
          'streaming_stt_websocket_error', {'service_id': config.serviceId, 'error': 'websocket'});
    } catch (_) {
      CustomSttLogService.instance.error(config.serviceId, 'connect');
      DebugLogManager.logWarning('streaming_stt_connect_error', {'service_id': config.serviceId, 'error': 'connect'});
    }

    if (generation == _generation) {
      _generation++;
      if (identical(_channel, attemptedChannel)) _channel = null;
      _status = PureSocketStatus.notConnected;
    }
    _closeChannelQuietly(attemptedChannel);
    return false;
  }

  void _startKeepAlive() {
    if (!config.sendKeepAlive) return;

    _keepAliveTimer?.cancel();
    _keepAliveTimer = Timer.periodic(config.keepAliveInterval, (_) {
      if (_status == PureSocketStatus.connected && _channel != null) {
        try {
          _channel!.sink.add(jsonEncode({'type': 'KeepAlive'}));
        } catch (e) {
          CustomSttLogService.instance.warning(config.serviceId, 'Keep-alive error: $e');
        }
      }
    });
  }

  void _handleMessage(dynamic message) {
    if (message is! String) {
      CustomSttLogService.instance.warning(config.serviceId, 'Non-string message received');
      return;
    }

    try {
      final json = jsonDecode(message);

      // Handle Deepgram-specific message types
      if (json is Map && json.containsKey('type')) {
        final type = json['type'];
        if (type == 'Metadata' || type == 'UtteranceEnd') {
          Logger.debug("[StreamingSTT] Received $type message");
          return;
        }
        if (type != 'Results') {
          return;
        }
      }

      // Parse using schema
      final result = SttTranscriptionResult.fromJsonWithSchema(json, config.responseSchema, audioOffsetSeconds: 0);

      if (result.isNotEmpty) {
        // Aggregate words by speaker (matching backend TranscriptSegment format)
        final segments = mergeTranscriptSegmentsBySpeaker(result.segments);

        if (segments.isNotEmpty) {
          onMessage(jsonEncode(segments));
        }
      }
    } catch (e, trace) {
      // A FormatException quotes the frame: log only its type and the frame length.
      CustomSttLogService.instance.error(config.serviceId, 'parse_error (length=${message.length})');
      Logger.handle(crashDiagnostic(e), trace, message: '${config.serviceId} parse error');
    }
  }

  @override
  void send(dynamic message) {
    if (_status != PureSocketStatus.connected || _channel == null) {
      return;
    }

    Uint8List audioData;
    if (message is Uint8List) {
      audioData = message;
    } else if (message is List<int>) {
      audioData = Uint8List.fromList(message);
    } else {
      CustomSttLogService.instance.warning(config.serviceId, 'Unsupported message type: ${message.runtimeType}');
      return;
    }

    // Buffer frames if minimum bytes threshold is set
    if (config.minBytesBeforeSend > 0) {
      _frameBuffer.add(audioData);
      _bufferedBytes += audioData.length;

      if (_bufferedBytes < config.minBytesBeforeSend) {
        return;
      }

      // Transcode individual frames (important for Opus which needs frame boundaries)
      if (config.transcoder != null) {
        try {
          audioData = config.transcoder!.transcodeFrames(_frameBuffer);
        } catch (e) {
          CustomSttLogService.instance.error(config.serviceId, 'Transcode error: $e');
          _frameBuffer.clear();
          _bufferedBytes = 0;
          return;
        }
      } else {
        // Only combine if no transcoding needed (raw PCM)
        final combined = Uint8List(_bufferedBytes);
        int offset = 0;
        for (final frame in _frameBuffer) {
          combined.setRange(offset, offset + frame.length, frame);
          offset += frame.length;
        }
        audioData = combined;
      }
      _frameBuffer.clear();
      _bufferedBytes = 0;
    } else {
      // No buffering - transcode single frame
      if (config.transcoder != null) {
        try {
          audioData = config.transcoder!.transcodeFrames([audioData]);
        } catch (e) {
          CustomSttLogService.instance.error(config.serviceId, 'Transcode error: $e');
          return;
        }
      }
    }

    // Send immediately to streaming endpoint
    try {
      _channel!.sink.add(audioData);
    } catch (e) {
      CustomSttLogService.instance.error(config.serviceId, 'Send error: $e');
    }
  }

  /// Sends [message] to the provider as a JSON text frame, in order with the audio frames
  /// already sent (see custom-stt.mdx). Returns false when the socket is not connected.
  @override
  bool sendControl(Map<String, dynamic> message) {
    if (_status != PureSocketStatus.connected || _channel == null) {
      return false;
    }
    try {
      _channel!.sink.add(jsonEncode(message));
      return true;
    } catch (e) {
      CustomSttLogService.instance.warning(config.serviceId, 'Control message error: $e');
      return false;
    }
  }

  /// Send close signal to streaming provider (e.g., Deepgram's CloseStream)
  void sendCloseSignal() {
    if (_status == PureSocketStatus.connected && _channel != null) {
      try {
        _channel!.sink.add(jsonEncode({'type': 'CloseStream'}));
      } catch (e) {
        CustomSttLogService.instance.warning(config.serviceId, 'Close signal error: $e');
      }
    }
  }

  @override
  Future disconnect() async {
    final generation = _generation;
    final channel = _channel;
    if (channel == null) return;
    _keepAliveTimer?.cancel();
    sendCloseSignal();

    // Give time for final results
    await Future.delayed(const Duration(milliseconds: 500));

    // The provider can close during the final-results wait and trigger a reconnect.
    if (generation != _generation) return;
    _closeChannelQuietly(channel);
    CustomSttLogService.instance.info(config.serviceId, 'Disconnected');
    onClosed();
  }

  @override
  Future stop() async {
    DebugLogManager.logEvent('streaming_stt_stopping', {'service_id': config.serviceId});
    _frameBuffer.clear();
    _bufferedBytes = 0;
    await disconnect();
  }

  @override
  void onConnected() {
    CustomSttLogService.instance.info(config.serviceId, 'Connected');
    _listener?.onConnected();
  }

  @override
  void onMessage(dynamic message) {
    _listener?.onMessage(message);
  }

  @override
  void onClosed([int? closeCode]) {
    if (_channel == null) return;
    _generation++;
    _channel = null;
    _status = PureSocketStatus.disconnected;
    _keepAliveTimer?.cancel();
    CustomSttLogService.instance.warning(config.serviceId, 'Closed with code: $closeCode');
    DebugLogManager.logEvent('streaming_stt_closed', {'service_id': config.serviceId, 'close_code': closeCode ?? -1});
    _listener?.onClosed(closeCode);
  }

  @override
  void onError(Object err, StackTrace trace) {
    _generation++;
    CustomSttLogService.instance.error(config.serviceId, 'Error: $err');
    DebugLogManager.logError(err, trace, 'streaming_stt_error', {'service_id': config.serviceId});
    // cancelOnError means onDone never fires after a stream error, so tear the
    // dead socket down here; otherwise it stays `connected` and is reused.
    _status = PureSocketStatus.disconnected;
    _keepAliveTimer?.cancel();
    _frameBuffer.clear();
    _bufferedBytes = 0;
    _closeChannelQuietly(_channel);
    _channel = null;
    _listener?.onError(err, trace);
  }
}
