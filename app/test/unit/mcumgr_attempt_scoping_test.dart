// The patched mcumgr_flutter keys each firmware update attempt's
// native manager and events by "<device>#<attempt>", and reports a failure with the native
// state it failed in. Exercised through the plugin's real platform channels.
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:mcumgr_flutter/mcumgr_flutter.dart' as mcumgr;
import 'package:mcumgr_flutter/proto/flutter_mcu.pb.dart';
import 'package:mcumgr_flutter/proto/flutter_mcu.pbenum.dart';

const _methods = MethodChannel('mcumgr_flutter/method_channel');
const _states = EventChannel('mcumgr_flutter/update_state_event_channel');
const _progress = EventChannel('mcumgr_flutter/update_progress_event_channel');

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
  final killed = <String>[];
  late MockStreamHandlerEventSink stateSink;

  setUp(() {
    killed.clear();
    messenger.setMockMethodCallHandler(_methods, (call) async {
      if (call.method == 'kill') killed.add(call.arguments as String);
      return null;
    });
    messenger.setMockStreamHandler(
      _states,
      MockStreamHandler.inline(onListen: (arguments, events) => stateSink = events),
    );
    messenger.setMockStreamHandler(_progress, MockStreamHandler.inline(onListen: (arguments, events) {}));
  });

  tearDown(() {
    messenger.setMockMethodCallHandler(_methods, null);
    messenger.setMockStreamHandler(_states, null);
    messenger.setMockStreamHandler(_progress, null);
  });

  ProtoUpdateStateChangesStreamArg failure(String key, ProtoUpdateStateChanges_FirmwareUpgradeState state) =>
      ProtoUpdateStateChangesStreamArg(
        uuid: key,
        updateStateChanges: ProtoUpdateStateChanges(oldState: state, newState: state),
        error: ProtoError(localizedDescription: 'SMP request failed'),
      );

  test('an attempt only hears its own events', () async {
    final factory = mcumgr.FirmwareUpdateManagerFactory();
    final first = await factory.getUpdateManager('pendant#1');
    await first.kill();
    expect(killed, ['pendant#1']);
    final second = await factory.getUpdateManager('pendant#2');
    final errors = <Object>[];
    final states = <mcumgr.FirmwareUpgradeState>[];
    final subscription = second.setup().listen(states.add, onError: errors.add);
    await pumpEventQueue();

    // A late failure from the killed attempt never reaches the new one.
    stateSink.success(failure('pendant#1', ProtoUpdateStateChanges_FirmwareUpgradeState.VALIDATE).writeToBuffer());
    await pumpEventQueue();
    expect(errors, isEmpty);

    stateSink.success(failure('pendant#2', ProtoUpdateStateChanges_FirmwareUpgradeState.VALIDATE).writeToBuffer());
    await pumpEventQueue();
    expect(errors, ['SMP request failed']);

    await subscription.cancel();
    await second.kill();
  });
}
