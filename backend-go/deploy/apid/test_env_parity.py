"""The env parity gate refuses the routes that reached production review without Python's settings."""

from copy import deepcopy
import re
import unittest
from unittest import mock

import env_parity
from env_parity import ACTIVITY, Inputs, Setting, check_route_env_parity
import env_reads

INPUTS = Inputs()


def inputs_with(**replaced) -> Inputs:
    """Production with some files changed. The Go scan is reused: none of these files change it."""
    inputs = Inputs(**replaced)
    inputs.units = INPUTS.units
    return inputs


VALUES = (env_parity.HERE / 'values-prod.yaml').read_text()


def changed(**env) -> Inputs:
    """Production with canary.env changed (None removes a name), and the chart admitting every name."""
    values = deepcopy(INPUTS.values)
    canary = values['canary']
    canary['env'] = [e for e in canary['env'] if e['name'] not in env]
    canary['env'] += [{'name': n, 'value': v} for n, v in env.items() if v is not None]
    names = ' '.join(f'"{n}"' for n in env)
    return inputs_with(
        values=values, template=INPUTS.template + f'\n{{{{- $envNames = concat $envNames (list {names}) }}}}\n'
    )


def python_has(inputs: Inputs, name: str, value: str) -> Inputs:
    inputs.python = {s: {**env, name: Setting('literal', value)} for s, env in INPUTS.python.items()}
    return inputs


def refused(route: str, inputs: Inputs = INPUTS) -> set[str]:
    return {f.name for f in check_route_env_parity([route], inputs=inputs)}


class KnownTraps(unittest.TestCase):
    """Each is refused as production stands today, and passes once apid has what Python has."""

    def test_trap_5_speech_profile_bucket(self):
        route = 'GET /v3/speech-profile'
        self.assertEqual(refused(route), {'BUCKET_SPEECH_PROFILES', ACTIVITY})
        finding = check_route_env_parity([route], inputs=INPUTS)[0]
        self.assertEqual((finding.unit, finding.go), ('speakers', 'unset'))
        self.assertIn('add BUCKET_SPEECH_PROFILES to templates/apid.yaml', str(finding))
        synced = changed(BUCKET_SPEECH_PROFILES='bucket', **{ACTIVITY: 'on'})
        # The value is on Cloud Run only, so a literal still cannot be compared until source has it.
        self.assertEqual(refused(route, synced), {'BUCKET_SPEECH_PROFILES'})
        self.assertEqual(refused(route, python_has(synced, 'BUCKET_SPEECH_PROFILES', 'bucket')), set())
        self.assertEqual(
            refused(route, python_has(synced, 'BUCKET_SPEECH_PROFILES', 'other')), {'BUCKET_SPEECH_PROFILES'}
        )

    def test_trap_7_dream_agent_release_channel(self):
        route = 'PUT /v1/users/release-channel'
        self.assertEqual(refused(route), {'DREAM_AGENT_ENABLED', ACTIVITY})
        finding = check_route_env_parity([route], inputs=INPUTS)[0]
        self.assertEqual((finding.unit, finding.python, finding.go), ('dream-cohort', "'true' (backend)", 'unset'))
        self.assertEqual(
            refused(route, changed(DREAM_AGENT_ENABLED='false', **{ACTIVITY: 'on'})), {'DREAM_AGENT_ENABLED'}
        )
        self.assertEqual(refused(route, changed(DREAM_AGENT_ENABLED='true', **{ACTIVITY: 'on'})), set())

    def test_trap_9_people_samples_and_message_thumbnails(self):
        for route, bucket in (
            ('GET /v1/users/people', 'BUCKET_SPEECH_PROFILES'),
            ('GET /v2/messages', 'BUCKET_CHAT_FILES'),
        ):
            with self.subTest(route):
                self.assertIn(bucket, refused(route))
                synced = python_has(changed(**{bucket: 'bucket'}), bucket, 'bucket')
                self.assertNotIn(bucket, refused(route, synced))
        # The same unit's live route signs nothing, so its exemption must not reach the people routes.
        self.assertEqual(
            INPUTS.routes['GET /v1/users/people'], INPUTS.routes['GET /v1/daily-summaries/{summary_id}/shared']
        )
        self.assertEqual(refused('GET /v1/daily-summaries/{summary_id}/shared'), set())

    def test_read_only_activity(self):
        route = 'GET /v1/users/me/subscription'
        (finding,) = (f for f in check_route_env_parity([route], inputs=INPUTS) if f.name == ACTIVITY)
        self.assertIn('stops recording user activity', str(finding))
        self.assertIn(f'add {ACTIVITY} to templates/apid.yaml', str(finding))
        self.assertIn(ACTIVITY, refused(route, changed(**{ACTIVITY: 'true'})))  # apid wants exactly "on"
        self.assertNotIn(ACTIVITY, refused(route, changed(**{ACTIVITY: 'on'})))
        # A route the chart serves writable records without the switch, and one Python never records on needs none.
        self.assertNotIn(ACTIVITY, refused('POST /v2/sync-local-files'))
        self.assertNotIn(ACTIVITY, refused('GET /v1/health'))


class Gate(unittest.TestCase):
    def test_production_passes(self):
        self.assertEqual(env_parity.check_contract(INPUTS, VALUES), [])
        self.assertEqual(env_parity.check_live(INPUTS), ([], []))

    def test_a_wave_that_adds_a_dark_route_fails(self):
        waves = deepcopy(INPUTS.waves)
        waves['waves'].append(
            {'name': 'speakers', 'routes': [{'unit': 'speakers', 'method': 'GET', 'pattern': '/v3/speech-profile'}]}
        )
        findings, stale = env_parity.check_live(inputs_with(waves=waves))
        self.assertEqual(
            {(f.route, f.name) for f in findings},
            {('GET /v3/speech-profile', 'BUCKET_SPEECH_PROFILES'), ('GET /v3/speech-profile', ACTIVITY)},
        )
        self.assertEqual(stale, [])

    def test_unblocking_developer_cards_checks_it(self):
        waves = deepcopy(INPUTS.waves)
        self.assertEqual(env_parity.wave_routes(waves)[1], ['developer-cards'])
        del waves['routePreconditions']['developer-cards']['blocked']
        findings, _ = env_parity.check_live(inputs_with(waves=waves))
        # Python enforces daily caps and apid answers 503 when it sees them: waves.json requires them unset.
        self.assertIn('LADDER_V1_MCP_DAILY_CAPS_ENABLED', {f.name for f in findings})

    def test_each_shared_setting_a_live_route_reads_is_required(self):
        live, _ = env_parity.wave_routes(INPUTS.waves)
        for name in ('REVIEW_SURFACE_MODE', 'CONVERSATIONS_V3', 'FAIR_USE_ENABLED', 'FIRESTORE_READ_LEVERS'):
            with self.subTest(name):
                self.assertIn(name, {f.name for f in check_route_env_parity(live, inputs=changed(**{name: None}))})
                self.assertIn(name, {f.name for f in check_route_env_parity(live, inputs=changed(**{name: '{}'}))})

    def test_an_own_setting_is_required(self):
        live, _ = env_parity.wave_routes(INPUTS.waves)
        findings = check_route_env_parity(live, inputs=changed(ADMIN_KEY_AUTH_ENABLED=None))
        self.assertEqual({f.problem for f in findings}, {'required by apid and unset'})

    def test_a_name_the_chart_refuses_is_reported_though_set(self):
        inputs = changed(DREAM_AGENT_ENABLED='true', **{ACTIVITY: 'on'})
        inputs.template = INPUTS.template
        problems = {f.name: f.problem for f in check_route_env_parity(['PUT /v1/users/release-channel'], inputs=inputs)}
        self.assertEqual(problems['DREAM_AGENT_ENABLED'], 'set for apid, but the chart refuses the name')
        self.assertIn(ACTIVITY, problems)

    def test_another_unit_needs_the_whole_lever_object(self):
        # apid has five levers. The memory list also reads memory_list_index_window, which Python has on.
        self.assertIn('FIRESTORE_READ_LEVERS', refused('GET /v3/memories'))

    def test_the_service_serving_the_route_is_the_comparison(self):
        route, name = 'POST /v2/sync-local-files', 'BATCH_ACCOUNT_PRIVACY_WRITER_ENABLED'
        for service, differs in (('backend-sync', False), ('backend-integration', True)):
            findings = check_route_env_parity([(route, service)], inputs=INPUTS)
            self.assertEqual(name in {f.name for f in findings}, differs, service)

    def test_an_exemption_ends_with_its_reason(self):
        inputs = python_has(inputs_with(), 'UNLIMITED_V2_BACKFILL_HOURS_CAP_HOURS', '48')
        self.assertEqual(
            refused('POST /v2/sync-local-files', inputs) & {'UNLIMITED_V2_BACKFILL_HOURS_CAP_HOURS'},
            {'UNLIMITED_V2_BACKFILL_HOURS_CAP_HOURS'},
        )
        contract = deepcopy(INPUTS.contract)
        contract['exemptions'].append({'unit': 'goals', 'env': ['HTTP_GET_TIMEOUT'], 'why': 'nothing'})
        contract['exemptions'][0]['routes'].append('GET /v3/speech-profile')
        _, stale = env_parity.check_live(inputs_with(contract=contract))
        self.assertEqual(len(stale), 2, stale)

    def test_an_unknown_route_or_service_is_an_error(self):
        with self.assertRaisesRegex(ValueError, 'declares no route'):
            check_route_env_parity(['GET /v3/speech-profiles'], inputs=INPUTS)
        with self.assertRaisesRegex(ValueError, 'unknown Python service'):
            check_route_env_parity(['GET /v3/speech-profile'], service='pusher', inputs=INPUTS)

    def test_command_line(self):
        with mock.patch('sys.stderr') as err:
            self.assertEqual(env_parity.main(['--route', 'GET /v3/speech-profile']), 1)
            self.assertEqual(env_parity.main(['--route', 'GET /nowhere']), 2)
        self.assertIn('BUCKET_SPEECH_PROFILES', ''.join(str(c.args[0]) for c in err.write.call_args_list))


class GeneratedBlock(unittest.TestCase):
    def test_a_python_change_is_drift_until_regenerated(self):
        inputs = python_has(inputs_with(), 'HTTP_GET_TIMEOUT', '45')
        (error,) = env_parity.check_contract(inputs, VALUES)
        self.assertIn('- - {name: HTTP_GET_TIMEOUT, value: "30"}', error)
        self.assertIn('+ - {name: HTTP_GET_TIMEOUT, value: "45"}', error)
        fixed = env_parity.with_generated(VALUES, env_parity.generated(inputs))
        self.assertEqual(env_parity.check_contract(inputs, fixed), [])
        self.assertEqual(fixed.replace('value: "45"', 'value: "30"'), VALUES)

    def test_a_setting_is_shared_or_apids_own(self):
        self.assertIn('OTHER', env_parity.check_contract(changed(OTHER='1'), VALUES)[0])
        inputs = python_has(inputs_with(), 'GO_BATCH_SESSION_BUCKET', 'bucket')
        self.assertIn('Python now sets', env_parity.check_contract(inputs, VALUES)[0])

    def test_a_live_only_value_cannot_be_generated(self):
        contract = {**INPUTS.contract, 'shared': ['BUCKET_SPEECH_PROFILES']}
        with self.assertRaisesRegex(ValueError, 'no production value in source'):
            env_parity.generated(Inputs(contract=contract))

    def test_the_markers_are_required(self):
        with self.assertRaisesRegex(ValueError, 'BEGIN and END'):
            env_parity.with_generated(VALUES.replace(env_parity.END, ''), '')


class Scan(unittest.TestCase):
    """The scan reads source with regular expressions, so check it against the source's own terms."""

    def test_every_literal_read_belongs_to_a_unit(self):
        # runCandidate and the apidfixture build serve no production route.
        skipped = {'fixture.go'}
        known = {n for names in INPUTS.units.values() for n in names}
        for file in sorted((env_reads.MODULE / env_reads.APID).glob('**/*.go')):
            if file.name.endswith('_test.go') or file.name in skipped:
                continue
            read = set(re.findall(r'(?:Getenv|LookupEnv|optionalEnv)\("(\w+)"\)', file.read_text()))
            self.assertLessEqual(read, known, file.name)

    def test_only_apid_reads_the_environment_itself(self):
        # A package that read it directly would be invisible unless apid passed it a lookup.
        allowed = {'internal/gatewaypolicy/load.go'}  # gatewayd's
        for root in ('internal', 'cmd/internal'):
            for file in (env_reads.MODULE / root).glob('**/*.go'):
                path = file.relative_to(env_reads.MODULE).as_posix()
                if file.name.endswith('_test.go') or 'test/' in path or path in allowed:
                    continue
                code = re.sub(r'//[^\n]*', '', file.read_text())
                self.assertNotRegex(code, r'\bos\.(?:Getenv|LookupEnv|Environ)\(', path)

    def test_openers_name_the_units_their_conditions_name(self):
        package = env_reads.package(env_reads.APID)
        openers = INPUTS.contract['openers']
        units = set(INPUTS.routes.values())

        def named(function: str) -> set[str]:
            key = ('batch', function) if ('batch', function) in package.functions else ('', function)
            ((body, imports),) = package.functions[key]
            args = re.findall(r'slices\.Contains\((?:opt\.)?names, (?:"([^"]+)"|(\w+)\.(\w+))\)', body)
            return {lit or env_reads.package(imports[pkg]).constants[name] for lit, pkg, name in args} & units

        for function in ('openDiagnostics', 'openAudioClients', 'configureMCPAuth', 'configureMCPProxy'):
            self.assertEqual(set(openers[function]), named(function), function)
        # It also names the receipt wait, for which it returns before reading anything of its own.
        self.assertEqual(set(openers['openReceiptUnits']), named('openReceiptUnits') - {'synchttp-receipts-wait'})
        # conversationListConfig reaches a unit through listConfig.
        users = set()
        for unit, method in env_reads.constructors(INPUTS.contract['constructors']).items():
            pending, seen = [method], set()
            while pending:
                key = pending.pop()
                if key in seen:
                    continue
                seen.add(key)
                for body, _ in package.functions.get(key, []):
                    pending += [('batch', n) for n in re.findall(r'\bb\.(\w+)', body)]
                    pending += [('', n) for n in re.findall(r'(?<![\w.])(\w+)\(', body)]
            if ('batch', 'listConfig') in seen:
                users.add(unit)
        self.assertEqual(set(openers['conversationListConfig']), users)

    def test_a_name_built_at_run_time_must_be_declared(self):
        for function in INPUTS.contract['composed']:
            contract = deepcopy(INPUTS.contract)
            del contract['composed'][function]
            with self.subTest(function), self.assertRaisesRegex(env_reads.ScanError, 'builds a variable name'):
                env_reads.unit_reads(contract)

    def test_a_constructor_without_a_unit_is_an_error(self):
        with self.assertRaisesRegex(env_reads.ScanError, 'captureEnd'):
            env_reads.constructors({u: n for u, n in INPUTS.contract['constructors'].items() if n != 'captureEnd'})

    def test_lookups_passed_to_other_packages_are_followed(self):
        for unit, name in (
            ('convwrite', 'SUBSCRIPTION_LAUNCH_DATE'),  # livepoll.New(..., os.LookupEnv)
            ('speakerstail', 'RECORDING_SPEAKER_RENAME_ENABLED'),  # speakerpicker.Bind(..., os.Getenv)
            ('voice-inbox', 'BUTTON_TO_AGENT_ENABLED'),  # LeadAgents{Getenv: os.Getenv}
            ('entity-pages', 'DREAM_AGENT_ELIGIBILITY'),  # reader.WithAudience(os.Getenv, 100)
            ('conversations', 'HOME_STEP_PROJECTION'),  # homeproject.ConfigKeys()
            ('conversations', 'OMI_HOME_VISIBILITY_INDEX_OWNERS'),
        ):  # homemode.EnvIndexOwners
            with self.subTest(unit):
                self.assertIn(name, INPUTS.units.get(unit, {}))


if __name__ == '__main__':
    unittest.main()
