import argparse
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
import unittest.mock

spec = importlib.util.spec_from_file_location('power_device_run', Path(__file__).with_name('power_device_run.py'))
device = importlib.util.module_from_spec(spec)
spec.loader.exec_module(device)

SERIAL = '192.168.1.20:5555'
PKG = 'com.friend.ios.dev'


def battery(powered=False, level=80, counter=3_000_000, voltage=4000):
    return (f'Current Battery Service state:\n  AC powered: false\n  USB powered: {str(powered).lower()}\n'
            f'  Wireless powered: false\n  Dock powered: false\n  status: 3\n  level: {level}\n'
            f'  voltage: {voltage}\n  Charge counter: {counter}\n')


def powerstats(cpu_uws, modem_uws, stamp):
    return ('ChannelId: 0, ChannelName: S2M_VDD_CPUCL2, ChannelSubsystem: CPU(BIG)\n'
            'ChannelId: 1, ChannelName: VSYS_PWR_MODEM, ChannelSubsystem: Modem\n'
            f'ChannelId: 0, Timestamp (ms): {stamp}, Duration (ms): {stamp}, Energy (uWs): {cpu_uws}\n'
            f'ChannelId: 1, Timestamp (ms): {stamp}, Duration (ms): {stamp}, Energy (uWs): {modem_uws}\n')


def checkin(user, system, active, mah):
    return '\n'.join(['9,0,i,uid,10234,com.friend.ios.dev', f'9,10234,l,cpu,{user},{system},0',
                      '9,10234,l,wl,omi:capture,0,f,0,1000,p,1', f'9,10234,l,nt,0,0,0,0,0,0,0,0,{active}',
                      f'9,10234,l,pwi,uid,{mah},0,0,0'])


class FakeAndroid:
    """Answers the exact adb commands the runner issues; records every argv."""

    def __init__(self, plugged_at=(), serial=SERIAL, pid='4242', restart=False, cpu_scale=1.0, hardware=True):
        self.calls, self.plugged_at, self.pid, self.restart = [], set(plugged_at), pid, restart
        self.hardware = hardware
        self.battery_reads = self.powerstats_reads = self.checkin_reads = self.pid_reads = 0
        self.cpu_scale = cpu_scale
        self.log = self.calls

    def __call__(self, argv, check=True, *, timeout=None):
        argv = device.guard_argv(argv)
        self.calls.append(argv)
        command = argv[4:] if argv[3:4] == ['shell'] else argv[3:]
        if command[:2] == ['getprop', 'ro.kernel.qemu']:
            return '0\n'
        if command[:2] == ['pm', 'path']:
            return f'package:/data/app/{PKG}/base.apk\n'
        if command == ['dumpsys', 'battery']:
            self.battery_reads += 1
            plugged = self.battery_reads in self.plugged_at
            counter = 3_000_000 - 1000 * self.battery_reads if self.hardware else -2147483648
            return battery(powered=plugged, counter=counter)
        if command[0] == 'pidof':
            self.pid_reads += 1
            return ('9999' if self.restart and self.pid_reads % 2 == 0 else self.pid) + '\n'
        if command == ['dumpsys', 'powerstats']:
            self.powerstats_reads += 1
            n = self.powerstats_reads
            return powerstats(1_000_000 * n, 500_000 * n, 60_000 * n) if self.hardware else ''
        if command == ['dumpsys', 'batterystats', '--checkin']:
            self.checkin_reads += 1
            n = self.checkin_reads
            return checkin(int(6000 * n * self.cpu_scale), 3000 * n, 30_000 * n, 0.5 * n)
        if command[:2] == ['run-as', PKG]:
            return f'rchar: 1\nwchar: 1\nwrite_bytes: {4096 * self.powerstats_reads}\n'
        raise AssertionError(f'unexpected command {argv}')


class GuardTests(unittest.TestCase):
    def test_destructive_and_production_commands_never_spawn(self):
        for argv in (['adb', 'uninstall', PKG], ['adb', 'shell', 'pm', 'clear', PKG],
                     ['adb', 'shell', 'am', 'force-stop', PKG], ['adb', 'shell', 'dumpsys', 'batterystats', '--reset'],
                     ['adb', 'shell', 'pidof', 'com.friend.ios'], ['adb', 'install', 'app.apk'],
                     ['xcrun', 'devicectl', 'device', 'process', 'terminate']):
            with self.assertRaises(device.AdmissionError, msg=argv):
                device.guard_argv(argv)
        self.assertEqual(device.guard_argv(['adb', 'shell', 'pidof', PKG])[-1], PKG)

    def test_shell_and_interpreter_wrappers_cannot_bypass_the_guard(self):
        for command in (
            f"sh -c 'adb -s {SERIAL} shell pm uninstall com.friend.ios'",
            f"/bin/bash -c 'adb -s {SERIAL} shell pm list packages'",
            f"env sh -c 'adb -s {SERIAL} shell true'",
            "python3 -c 'import os; os.system(\"adb shell pm uninstall com.friend.ios.dev\")'",
            "/usr/bin/python3.12 helper.py",
            f"adb -s {SERIAL} shell sh -c 'pm list packages'",
            f"adb -s {SERIAL} shell 'pm uninstall com.friend.ios.dev'",
            f"adb -s {SERIAL} shell 'pm clear com.friend.ios.dev'",
            f"adb -s {SERIAL} shell am force-stop com.friend.ios.dev",
            f"adb -s {SERIAL} shell setprop debug.target com.friend.ios",
            "xcrun devicectl device erase --device U1",
            "xargs adb shell",
            "nice -n 19 adb shell true",
        ):
            with self.assertRaises(device.AdmissionError, msg=command):
                device.guard_prepare(command)

    def test_prepare_allows_only_direct_adb_or_xcrun(self):
        ok = device.guard_prepare(f'adb -s {SERIAL} shell setprop debug.omi.variant a')
        self.assertEqual(ok[0], 'adb')
        self.assertEqual(device.guard_prepare(f'adb -s {SERIAL} shell settings put global x com.friend.ios.dev')[0],
                         'adb')
        with self.assertRaises(device.AdmissionError):
            device.guard_prepare('curl https://api.omi.me/reset')
        with self.assertRaises(device.AdmissionError):
            device.guard_prepare('')

    def test_parse_args_rejects_wrapped_prepare_before_any_trial(self):
        base = ['--platform', 'android', '--device', SERIAL, '--scenario', 'idle', '--out', '/tmp/x',
                '--keep-app-running']
        with self.assertRaises(device.AdmissionError):
            device.parse_args(base + ['--prepare-a', f"sh -c 'adb -s {SERIAL} shell pm uninstall com.friend.ios'"])

    def test_keep_app_running_is_mandatory(self):
        base = ['--platform', 'android', '--device', SERIAL, '--scenario', 'idle', '--out', '/tmp/x']
        with self.assertRaises(device.AdmissionError):
            device.parse_args(base)
        with self.assertRaises(device.AdmissionError):
            device.parse_args(base + ['--keep-app-running', '--seconds', '10'])
        with self.assertRaises(device.AdmissionError):
            device.parse_args(base + ['--keep-app-running', '--order', 'AAAA'])
        self.assertEqual(device.parse_args(base + ['--keep-app-running']).order, 'ABAB')

    def test_trial_labels_interleave(self):
        self.assertEqual(device.trial_labels('ABAB'), [('A', 'A1'), ('B', 'B1'), ('A', 'A2'), ('B', 'B2')])


class AndroidParserTests(unittest.TestCase):
    def test_dumpsys_battery_and_charging(self):
        parsed = device.parse_dumpsys_battery(battery(powered=True))
        self.assertTrue(device.charging(parsed))
        self.assertEqual(parsed['charge_counter_uah'], 3_000_000)
        self.assertEqual(parsed['voltage_mv'], 4000)
        self.assertFalse(device.charging(device.parse_dumpsys_battery(battery())))
        self.assertIsNone(device.parse_dumpsys_battery(battery(counter=-2147483648))['charge_counter_uah'])
        with self.assertRaises(device.AdmissionError):
            device.parse_dumpsys_battery('level: 50\n')

    def test_powerstats_delta_gives_average_mw(self):
        before = device.parse_powerstats(powerstats(1_000_000, 500_000, 10_000))
        after = device.parse_powerstats(powerstats(4_000_000, 2_000_000, 70_000))
        self.assertEqual(before['1']['name'], 'VSYS_PWR_MODEM')
        delta = device.powerstats_delta(before, after)
        self.assertEqual(delta['rails_uws'], {'S2M_VDD_CPUCL2': 3_000_000, 'VSYS_PWR_MODEM': 1_500_000})
        self.assertEqual(delta['average_mw'], 75.0)           # 4.5 J / 60 s
        self.assertEqual(delta['energy_mwh'], 1.25)
        self.assertIsNone(device.powerstats_delta({}, after))
        with self.assertRaises(ValueError):
            device.powerstats_delta(after, before)

    def test_coulomb_counter(self):
        start = device.parse_dumpsys_battery(battery(counter=3_000_000))
        end = device.parse_dumpsys_battery(battery(counter=2_990_000))
        result = device.coulomb(start, end, 3600)
        self.assertEqual(result['charge_drop_uah'], 10_000)
        self.assertEqual(result['energy_mwh'], 40.0)
        self.assertEqual(result['average_mw'], 40.0)
        self.assertIsNone(device.coulomb(end, start, 3600))

    def test_perfetto_config_enables_rails(self):
        config = device.perfetto_config(600_000)
        self.assertIn('collect_power_rails: true', config)
        self.assertIn('duration_ms: 600000', config)


class AndroidTrialTests(unittest.TestCase):
    def test_unplugged_trial_is_qualified_and_never_mutates(self):
        fake = FakeAndroid()
        summary = device.android_trial(fake, SERIAL, PKG, 60, 'A1', 'idle', False, sleep=lambda s: None)
        self.assertEqual(summary['qualification'], 'qualified_baseline')
        self.assertFalse(summary['diagnostic_only'])
        self.assertEqual(summary['measured']['headline_source'], 'odpm')
        self.assertEqual(summary['measured']['headline_value'], 25.0)  # 1.5 J / 60 s
        self.assertEqual(summary['budgets']['cpu']['user_ms_per_min'], 6000.0)
        self.assertEqual(summary['budgets']['radio']['duty_cycle'], 0.5)
        self.assertEqual(summary['budgets']['disk']['bytes_written_per_min'], 4096.0)
        self.assertEqual(summary['measured']['app_attributed_mah'], 0.5)
        self.assertNotIn('disk', summary['unavailable'])
        flat = [token for argv in fake.calls for token in argv]
        for forbidden in ('uninstall', 'install', 'force-stop', 'clear', 'start', 'monkey'):
            self.assertNotIn(forbidden, flat)

    def test_charging_is_rejected_unless_diagnostic(self):
        with self.assertRaises(device.AdmissionError):
            device.android_trial(FakeAndroid(plugged_at={1}), SERIAL, PKG, 60, 'A1', 'idle', False, sleep=lambda s: None)
        with self.assertRaises(device.AdmissionError):   # plugged in mid-run
            device.android_trial(FakeAndroid(plugged_at={2}), SERIAL, PKG, 60, 'A1', 'idle', False, sleep=lambda s: None)
        summary = device.android_trial(FakeAndroid(plugged_at={1}), SERIAL, PKG, 60, 'A1', 'idle', True,
                                       sleep=lambda s: None)
        self.assertTrue(summary['diagnostic_only'])
        self.assertEqual(summary['qualification'], 'diagnostic_only')

    def test_no_hardware_headline_fails_qualification(self):
        summary = device.android_trial(FakeAndroid(hardware=False), SERIAL, PKG, 60, 'A1', 'idle', False,
                                       sleep=lambda s: None)
        self.assertIsNone(summary['measured']['odpm'])
        self.assertIsNone(summary['measured']['coulomb'])
        self.assertNotIn('headline_value', summary['measured'])
        self.assertFalse(summary['qualified_baseline'])
        self.assertTrue(summary['diagnostic_only'])
        self.assertEqual(summary['qualification_failure'], 'no_hardware_headline')
        qualified = device.android_trial(FakeAndroid(), SERIAL, PKG, 60, 'A1', 'idle', False, sleep=lambda s: None)
        with self.assertRaises(ValueError):   # a proxy estimate never stands in for hardware
            device.scorer.compare([qualified, qualified], [summary, summary])
        unmeasured = dict(summary, diagnostic_only=False, qualified_baseline=True)
        with self.assertRaises(ValueError):
            device.scorer.compare([qualified, qualified], [unmeasured, unmeasured])

    def test_batch_without_hardware_headline_is_not_a_baseline(self):
        with tempfile.TemporaryDirectory() as directory:
            args = argparse.Namespace(platform='android', device=SERIAL, package=PKG, scenario='idle', seconds=60,
                                      order='AB', prepare_a=None, prepare_b=None, out=directory,
                                      allow_charging_diagnostic=False, xctrace_impact_column=None,
                                      max_regression_percent=5.0, max_cv_percent=10.0)
            receipt = device.run_batch(args, run=FakeAndroid(hardware=False), sleep=lambda s: None)
        self.assertFalse(receipt['qualified_baseline'])
        self.assertEqual(receipt['qualification'], 'diagnostic_only')
        self.assertNotIn('comparison', receipt)

    def test_admission_fails_closed(self):
        with self.assertRaises(device.AdmissionError):
            device.android_trial(FakeAndroid(), 'R5CT1234', PKG, 60, 'A1', 'idle', False, sleep=lambda s: None)
        with self.assertRaises(device.AdmissionError):
            device.android_trial(FakeAndroid(), SERIAL, 'com.friend.ios', 60, 'A1', 'idle', False, sleep=lambda s: None)
        with self.assertRaises(device.AdmissionError):
            device.android_trial(FakeAndroid(pid='1 2'), SERIAL, PKG, 60, 'A1', 'idle', False, sleep=lambda s: None)
        with self.assertRaises(device.AdmissionError):
            device.android_trial(FakeAndroid(restart=True), SERIAL, PKG, 60, 'A1', 'idle', False, sleep=lambda s: None)

    def test_abab_batch_writes_receipt_and_comparison(self):
        with tempfile.TemporaryDirectory() as directory:
            args = argparse.Namespace(platform='android', device=SERIAL, package=PKG, scenario='idle', seconds=60,
                                      order='ABAB', prepare_a=None, prepare_b=None, out=directory,
                                      allow_charging_diagnostic=False, xctrace_impact_column=None,
                                      max_regression_percent=5.0, max_cv_percent=10.0)
            receipt = device.run_batch(args, run=FakeAndroid(), sleep=lambda s: None)
            self.assertEqual(receipt['qualification'], 'qualified_baseline')
            self.assertEqual(receipt['arms'], {'A': ['A1', 'A2'], 'B': ['B1', 'B2']})
            self.assertIn('comparison', receipt)
            on_disk = json.loads((Path(directory) / 'power_device_receipt.json').read_text())
            self.assertEqual(len(on_disk['trials']), 4)
            self.assertTrue((Path(directory) / 'B2' / 'power_summary.json').is_file())

    def test_prepare_commands_are_guarded(self):
        with tempfile.TemporaryDirectory() as directory:
            args = argparse.Namespace(platform='android', device=SERIAL, package=PKG, scenario='idle', seconds=60,
                                      order='AB', prepare_a='adb -s x uninstall com.friend.ios.dev', prepare_b=None,
                                      out=directory, allow_charging_diagnostic=False, xctrace_impact_column=None,
                                      max_regression_percent=5.0, max_cv_percent=10.0)
            with self.assertRaises(device.AdmissionError):
                device.run_batch(args, run=FakeAndroid(), sleep=lambda s: None)


TOC = '<trace-toc><run number="1"><data><table schema="power-impact"/><table schema="cpu-profile"/>' \
      '<table schema="os-signpost"/></data></run></trace-toc>'
TABLE = ('<trace-query-result><node><schema name="power-impact"><col><mnemonic>time</mnemonic></col>'
         '<col><mnemonic>cpu-impact</mnemonic></col><col><mnemonic>network-impact</mnemonic></col></schema>'
         '<row><start-time>0</start-time><fixed-decimal id="1">2.5</fixed-decimal><fixed-decimal id="2">1.5</fixed-decimal></row>'
         '<row><start-time>1</start-time><fixed-decimal ref="1"/><sentinel/></row>'
         '</node></trace-query-result>')


class IosTests(unittest.TestCase):
    def test_xctrace_table_resolves_refs_and_sentinels(self):
        self.assertEqual(device.parse_xctrace_toc(TOC), ['cpu-profile', 'os-signpost', 'power-impact'])
        schema, columns, rows = device.parse_xctrace_table(TABLE)
        self.assertEqual(schema, 'power-impact')
        self.assertEqual(rows[1], {'time': '1', 'cpu-impact': '2.5', 'network-impact': None})
        measured = device.summarize_xctrace([(schema, columns, rows)])
        self.assertEqual(measured['headline_unit'], 'power_impact')
        self.assertEqual(measured['headline_value'], 3.25)   # (4.0 + 2.5) / 2
        self.assertEqual(measured['xctrace']['power-impact']['columns']['cpu-impact']['n'], 2)
        only_cpu = device.summarize_xctrace([(schema, columns, rows)], impact_columns=['cpu-impact'])
        self.assertEqual(only_cpu['headline_value'], 2.5)

    def fake_ios(self, transport, battery=('false', 'false')):
        """battery: (BatteryIsCharging, ExternalConnected) plist values, or None for an unreadable probe."""
        apps = {'result': {'apps': [{'bundleIdentifier': device.IOS_DEV_BUNDLE,
                                     'url': 'file:///private/var/containers/Bundle/Application/X/Runner.app/'}]}}
        processes = {'result': {'runningProcesses': [
            {'processIdentifier': 77, 'executable': 'file:///private/var/containers/Bundle/Application/X/Runner.app/Runner'},
            {'processIdentifier': 78, 'executable': 'file:///private/var/containers/Bundle/Application/X/Runner.app/PlugIns/W.appex/W'},
            {'processIdentifier': 90, 'executable': 'file:///private/var/containers/Bundle/Application/Y/Runner.app/Runner'}]}}
        devices = {'result': {'devices': [{'hardwareProperties': {'udid': 'U1'},
                                           'connectionProperties': {'transportType': transport}}]}}
        calls = []
        timeouts = {}

        def run(argv, check=True, *, timeout=None):
            argv = device.guard_argv(argv)
            calls.append(argv)
            timeouts.setdefault(argv[2] if argv[:2] == ['xcrun', 'xctrace'] else argv[0], []).append(timeout)
            if argv[:4] == ['xcrun', 'devicectl', 'list', 'devices']:
                return json.dumps(devices)
            if argv[3:5] == ['info', 'apps']:
                return json.dumps(apps)
            if argv[3:5] == ['info', 'processes']:
                return json.dumps(processes)
            if argv[2] == 'record':
                return ''
            if '--toc' in argv:
                return TOC
            if '--xpath' in argv:
                return TABLE
            if argv[0] == 'ideviceinfo':
                if battery is None:
                    raise RuntimeError('ideviceinfo: No device found')
                return ('<?xml version="1.0" encoding="UTF-8"?><plist version="1.0"><dict>'
                        f'<key>BatteryIsCharging</key><{battery[0]}/>'
                        f'<key>ExternalConnected</key><{battery[1]}/>'
                        '<key>BatteryCurrentCapacity</key><integer>80</integer></dict></plist>')
            raise AssertionError(argv)
        run.calls = calls
        run.timeouts = timeouts
        return run

    def test_wireless_trial_attaches_to_dev_runner_only(self):
        run = self.fake_ios('localNetwork')
        with tempfile.TemporaryDirectory() as directory:
            summary = device.ios_trial(run, 'U1', 60, 'A1', 'idle', False, directory)
        self.assertEqual(summary['qualification'], 'qualified_baseline')
        self.assertEqual(summary['device']['pid'], 77)
        record = next(argv for argv in run.calls if argv[2] == 'record')
        self.assertEqual(record[record.index('--attach') + 1], '77')
        self.assertEqual(record[record.index('--template') + 1], 'Power Profiler')
        exported = [argv for argv in run.calls if '--xpath' in argv]
        self.assertEqual(len(exported), 2)   # power-impact + cpu-profile, not os-signpost
        probes = [argv for argv in run.calls if argv[0] == 'ideviceinfo']
        self.assertEqual(len(probes), 2)     # verified unplugged before and after the trace
        self.assertIn('-n', probes[0])       # network lockdown for a wireless device
        self.assertTrue(summary['qualified_baseline'])

    def test_wireless_transport_with_charging_observed_fails_closed(self):
        for state in (('true', 'false'), ('false', 'true')):   # charging, or MagSafe/Qi connected
            with tempfile.TemporaryDirectory() as directory:
                with self.assertRaises(device.AdmissionError, msg=state):
                    device.ios_trial(self.fake_ios('localNetwork', state), 'U1', 60, 'A1', 'idle', False, directory)
                summary = device.ios_trial(self.fake_ios('localNetwork', state), 'U1', 60, 'A1', 'idle', True,
                                           directory)
            self.assertTrue(summary['diagnostic_only'])
            self.assertFalse(summary['qualified_baseline'])
            self.assertEqual(summary['qualification_failure'], 'charging')

    def test_wireless_transport_with_unverified_battery_fails_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(device.AdmissionError):
                device.ios_trial(self.fake_ios('localNetwork', None), 'U1', 60, 'A1', 'idle', False, directory)
            summary = device.ios_trial(self.fake_ios('localNetwork', None), 'U1', 60, 'A1', 'idle', True, directory)
        self.assertTrue(summary['diagnostic_only'])
        self.assertEqual(summary['qualification_failure'], 'charging_unverified')
        self.assertIsNone(device.ios_battery(lambda argv, check=True: '<plist><dict/></plist>', 'U1', 'localNetwork'))

    def test_long_trace_gets_a_subprocess_timeout_beyond_its_time_limit(self):
        run = self.fake_ios('localNetwork')
        with tempfile.TemporaryDirectory() as directory:
            device.ios_trial(run, 'U1', 600, 'A1', 'idle', False, directory)
        record = next(argv for argv in run.calls if argv[2] == 'record')
        self.assertEqual(record[record.index('--time-limit') + 1], '600s')
        self.assertEqual(len(run.timeouts['record']), 1)
        self.assertGreater(run.timeouts['record'][0], 600)
        self.assertTrue(all(limit > 600 for limit in run.timeouts['export']))
        self.assertEqual(device.trace_timeout(30), 180)

    def test_runner_applies_per_call_timeout_override(self):
        runner = device.Runner(timeout=180)
        completed = device.subprocess.CompletedProcess([], 0, stdout='ok', stderr='')
        with unittest.mock.patch.object(device.subprocess, 'run', return_value=completed) as spawn:
            runner(['xcrun', 'xctrace', 'version'])
            runner(['xcrun', 'xctrace', 'version'], timeout=720)
        self.assertEqual([call.kwargs['timeout'] for call in spawn.call_args_list], [180, 720])

    def test_wired_iphone_is_charging(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(device.AdmissionError):
                device.ios_trial(self.fake_ios('wired'), 'U1', 60, 'A1', 'idle', False, directory)
            summary = device.ios_trial(self.fake_ios('wired'), 'U1', 60, 'A1', 'idle', True, directory)
        self.assertTrue(summary['diagnostic_only'])


def trace_xml(name, columns, rows, continuation=()):
    schema = ''.join(f'<col><mnemonic>{column}</mnemonic></col>' for column in columns.split())
    content = ''.join(f'<row>{row}</row>' for row in rows)
    extra = ''.join(f'<row>{row}</row>' for row in continuation)
    return (f'<trace-query-result><node><schema name="{name}">{schema}</schema>{content}</node>'
            + (f'<node>{extra}</node>' if extra else '') + '</trace-query-result>')


def span(start, length):
    return f'<start-time>{round(start * 1e9)}</start-time><duration>{round(length * 1e9)}</duration>'


class FakePowerProfiler:
    """Xcode 27-style mnemonics, nested IDs, continuation tables and nanoseconds."""

    process = '<process id="p" fmt="Runner (42)"><pid id="pid">42</pid></process>'
    ref = '<process ref="p"/>'

    def __init__(self, charging=False):
        self.calls = []
        p, ref = self.process, self.ref
        self.tables = {}

        def table(name, columns, rows, continuation=()):
            self.tables[name] = trace_xml(name, columns, rows, continuation)

        def impact(start, length, process, kind, cpu, display, gpu, network, instructions, wifi):
            # Put nonzero poison values in unrelated lanes to catch mixed-row averaging.
            return (span(start, length) + process + f'<impact>{cpu}</impact><impact>{display}</impact>'
                    f'<impact>{gpu}</impact><impact>{network}</impact><uint64>{instructions}</uint64>'
                    f'<size-in-bytes>{wifi}</size-in-bytes><uint32>{kind}</uint32>')

        table('DeviceChargingState', 'start duration', [span(12, 4)] if charging else [])
        table('ProcessLifecycleChange', 'start duration process application-period', [
            span(0, 2) + p + '<app-period id="bg" fmt="Background">Background</app-period>',
            span(2, 128) + ref + '<app-period fmt="Foreground">Foreground</app-period>',
            span(130, 120) + ref + '<app-period ref="bg"/>',
        ])
        table('DisplayBrightnessLevel', 'start duration brightness', [
            span(0, 131) + '<display-brightness id="bright" fmt="63%">63</display-brightness>',
            span(131, 112) + '<display-brightness fmt="4%">4</display-brightness>',
            span(243, 7) + '<display-brightness ref="bright"/>',
        ])
        table('SystemPowerLevel', 'start duration power-usage', [
            span(0, 1) + '<percent-per-hour fmt="5841.1%/hr">5841.134817625</percent-per-hour>',
            span(1, 64) + '<percent-per-hour>40</percent-per-hour>',
            span(65, 65) + '<percent-per-hour>26</percent-per-hour>',
            span(130, 113) + '<percent-per-hour>9.7</percent-per-hour>',
            span(243, 7) + '<percent-per-hour>52</percent-per-hour>',
        ])
        table('ProcessSubsystemPowerImpact',
              'start duration process cpu-impact display-impact gpu-impact networking-impact cpu-instructions '
              'wifi-transmitted row-kind', [
                  impact(2, 128, p, 0, 9.9, 1.2, 999, 999, 768_000_000_000, 999),
                  impact(2, 128, ref, 2, 999, 999, 1.94, 999, 999, 999),
                  impact(129, 2, ref, 1, 999, 999, 999, 1, 999, 2048),
              ])
        table('ProcessQOSExecution', 'start duration process qos-duration qos-class', [
            span(2, 128) + p + '<duration-on-core>256000000000</duration-on-core>'
            '<quality-of-service-class id="default" fmt="Default">2</quality-of-service-class>',
            span(129, 2) + ref + '<duration-on-core>2000000000</duration-on-core>'
            '<quality-of-service-class fmt="User Interactive">5</quality-of-service-class>',
            span(130, 120) + ref + '<duration-on-core>180000000000</duration-on-core><quality-of-service-class ref="default"/>',
        ])
        table('SystemThermalState', 'start duration thermal-state', [
            span(0, 68) + '<thermal-state fmt="Fair">Fair</thermal-state>',
            span(68, 182) + '<thermal-state fmt="Serious">Serious</thermal-state>',
        ])
        table('SystemSleepState', 'start duration', [span(135, 2)])
        table('OSSignpostIntervals', 'start duration name process', [
            span(20, .268) + '<signpost-name id="hang">HangInterval</signpost-name>' + p,
            span(35, .921) + '<signpost-name ref="hang"/><process><pid>11</pid></process>',
        ], [
            span(80, .616) + '<signpost-name ref="hang"/>' + ref,
            span(244, .500) + '<signpost-name ref="hang"/>' + ref,
        ])
        table('MicrostackshotsProfile', 'timestamp core process thread backtrace weight', [
            '<event-time>34000000000</event-time><core fmt="CPU 5 (P Core)">5</core>' + p +
            '<thread id="t" fmt="DartWorker"><tid>4</tid></thread>'
            '<backtrace id="b"><frame id="f" addr="0x1020"><binary id="img" name="Flutter" '
            'UUID="12345678-0000-0000-0000-000000000000" arch="arm64" load-addr="0x1000"/></frame>'
            '<frame ref="f"/></backtrace><uint64>2</uint64>',
            '<event-time>140000000000</event-time><core fmt="CPU 1 (E Core)">1</core>' + ref +
            '<thread ref="t"/><backtrace ref="b"/><uint64>1</uint64>',
        ])

    def __call__(self, argv):
        self.calls.append(argv)
        if argv[:2] == ['/usr/bin/aa', 'extract']:
            (Path(argv[-1]) / 'capture.atrc').touch()
            return ''
        if argv[:3] == ['xcrun', 'xctrace', 'import']:
            Path(argv[-1]).mkdir()
            return ''
        if argv[:3] == ['xcrun', 'dwarfdump', '--uuid']:
            return 'UUID: 12345678-0000-0000-0000-000000000000 (arm64) Flutter'
        if argv[:2] == ['xcrun', 'atos']:
            return 'Dart_Invoke\n'
        if argv[-1] == '--toc':
            tables = ''.join(f'<table schema="{name}"/>' for name in self.tables)
            return ('<trace-toc><run number="1"><info><target><device os-version="27.2.1"/></target>'
                    '<summary><duration>250</duration><instruments-version>27.2</instruments-version></summary>'
                    '</info><processes><process name="Runner" pid="42"/></processes>'
                    f'<data>{tables}</data></run></trace-toc>')
        return self.tables[argv[-1].split('"')[-2]]


class IosImportTests(unittest.TestCase):
    def run_import(self, root, fake, suffix='.trace', extra=()):
        source = root / f'PowerProfiler{suffix}'
        source.touch()
        out = root / 'out'
        args = device.parse_import_args(['--input', str(source), '--out', str(out), '--label', 'prod',
                                        '--scenario', 'pendant_fg_bg', *extra])
        summary = device.ios_import(args, fake)
        receipt = json.loads((out / 'power_device_receipt.json').read_text())
        self.assertEqual(sorted(path.name for path in out.iterdir()),
                         ['ios_import_summary.json', 'power_device_receipt.json'])
        return summary, receipt

    def test_lifecycle_power_qos_and_signposts(self):
        with tempfile.TemporaryDirectory() as directory:
            summary, receipt = self.run_import(Path(directory), FakePowerProfiler())
        self.assertTrue(summary['verified_unplugged'])
        self.assertTrue(receipt['qualified_baseline'])
        self.assertEqual(receipt['schema'], 'omi.power_device_receipt/v1')
        self.assertEqual(receipt['trials'][0]['measured']['headline_unit'], 'pct_per_hr')
        fg, bg, all_phases = (summary['phases'][name] for name in ('foreground', 'background', 'all'))
        self.assertEqual(summary['unlock_tail_start_s'], 243)
        self.assertEqual(fg['duration_s'], 128)
        self.assertEqual(bg['duration_s'], 113)
        self.assertEqual(all_phases['duration_s'], 250)
        self.assertEqual(all_phases['system_power']['init_spikes_filtered'], 1)
        self.assertAlmostEqual(fg['system_power']['pct_per_hr'], (63 * 40 + 65 * 26) / 128, places=5)
        self.assertEqual(bg['system_power']['pct_per_hr'], 9.7)
        self.assertAlmostEqual(fg['cpu']['active_cores'], 257 / 128, delta=1e-6)
        self.assertEqual(bg['cpu']['qos']['Default']['cpu_s'], 169.5)
        self.assertEqual(fg['cpu']['qos']['User Interactive']['cpu_s'], 1)
        self.assertEqual(fg['process_power_by_row_kind']['0']['cpu-impact'], 9.9)
        self.assertEqual(fg['process_power_by_row_kind']['2']['gpu-impact'], 1.94)
        self.assertEqual(fg['process_power_by_row_kind']['1']['wifi-transmitted'], 1024)
        self.assertEqual(bg['process_power_by_row_kind']['1']['wifi-transmitted'], 1024)
        self.assertEqual(fg['thermal'][1]['start_s'], 68)
        self.assertEqual(bg['thermal'][0]['state'], 'Serious')
        self.assertEqual(bg['sleep_intervals'], 1)
        self.assertEqual(fg['hangs'], {'count': 2, 'max_ms': 616.0, 'durations_ms': [268.0, 616.0]})
        self.assertEqual(bg['hangs']['count'], 0)
        self.assertEqual(all_phases['hangs']['count'], 3)
        self.assertEqual(all_phases['microstackshots']['weighted_samples'], 3)
        self.assertEqual(fg['microstackshots']['core_share_pct']['P'], 100)
        self.assertEqual(bg['microstackshots']['top_offsets'][0]['offset'], '0x20')

    def test_charging_or_missing_table_is_diagnostic_even_when_acknowledged(self):
        for missing, allow in [(False, False), (False, True), (True, False)]:
            with self.subTest(missing=missing, allow=allow), tempfile.TemporaryDirectory() as directory:
                fake = FakePowerProfiler(charging=True)
                if missing:
                    del fake.tables['DeviceChargingState']
                rich, receipt = self.run_import(Path(directory), fake, extra=['--allow-charging-diagnostic'] if allow else [])
                self.assertFalse(rich['verified_unplugged'])
                self.assertTrue(receipt['diagnostic_only'])
                self.assertEqual(receipt['qualification_failure'], 'charging_unverified' if missing else 'charging')
                with self.assertRaisesRegex(ValueError, 'diagnostic'):
                    device.scorer.compare(receipt['trials'], receipt['trials'], min_runs=1)

    def test_archive_and_atrc_dispatch_and_symbolication(self):
        for suffix in ('.trace', '.atrc', '.aar'):
            with self.subTest(suffix=suffix), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                dsym = root / 'Flutter.dSYM/Contents/Resources/DWARF/Flutter'
                dsym.parent.mkdir(parents=True)
                dsym.touch()
                fake = FakePowerProfiler()
                rich, _ = self.run_import(root, fake, suffix, ['--dsym-dir', str(root)])
                operations = [call[:3] for call in fake.calls]
                self.assertEqual(any(call[:2] == ['/usr/bin/aa', 'extract'] for call in fake.calls), suffix == '.aar')
                self.assertEqual(['xcrun', 'xctrace', 'import'] in operations, suffix != '.trace')
                self.assertIn('Dart_Invoke', str(rich['phases']['foreground']['microstackshots']['top_offsets']))
                self.assertTrue(any(call[-3:] == ['-l', '0x1000', '0x1020'] for call in fake.calls))

    def test_fallback_headline_and_incomplete_phase(self):
        with tempfile.TemporaryDirectory() as directory:
            fake = FakePowerProfiler()
            del fake.tables['SystemPowerLevel']
            del fake.tables['ProcessLifecycleChange']
            rich, receipt = self.run_import(Path(directory), fake)
            self.assertEqual(rich['qualification_failure'], 'missing_lifecycle_phase')
            self.assertEqual(receipt['trials'][0]['measured']['headline_unit'], 'power_impact')
            self.assertAlmostEqual(receipt['trials'][0]['measured']['headline_value'], 14.04)


if __name__ == '__main__':
    unittest.main()
