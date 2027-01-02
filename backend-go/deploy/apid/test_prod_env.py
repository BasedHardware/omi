"""Compare Helm output to the actual production overlay plus inherited defaults."""

import json
from pathlib import Path
import subprocess
import sys
import unittest

import yaml

HERE = Path(__file__).resolve().parent
BACKEND = HERE.parents[2] / 'backend'
sys.path.insert(0, str(BACKEND / 'deploy'))
sys.path.insert(0, str(HERE))
import compose_runtime_env  # noqa: E402
import env_parity  # noqa: E402

# Settings with no corresponding literal/reference in the three Cloud Run services.
# If Python starts declaring one it must enter the comparison.
CONTRACT = json.loads((HERE / 'env_parity.json').read_text())
UNPAIRED = set(CONTRACT['goOnly']) | {
    'GOMEMLIMIT',  # Go runtime
    'GITHUB_TOKEN', 'ADMIN_KEY',  # Cloud Run live_only
    'REDIS_DB_HOST', 'REDIS_DB_PASSWORD',  # injected separately by each platform
}


def rendered():
    manifest = subprocess.check_output([
        'helm', 'template', 'dark', HERE, '-f', HERE / 'values-prod.yaml',
        '--set-string', 'image.digest=sha256:' + 'a' * 64,
    ])
    deploy, = (o for o in yaml.safe_load_all(manifest) if o and o['kind'] == 'Deployment')
    container, = deploy['spec']['template']['spec']['containers']
    return container['env']


class ProdEnv(unittest.TestCase):
    def test_shared_env(self):
        prod = compose_runtime_env.compose_environment('prod')
        services = prod['cloud_run']['services']
        external = yaml.safe_load((BACKEND / 'charts/backend-secrets/prod_omi_backend_secrets_values.yaml').read_text())['externalSecret']
        keys = {k['secretKey']: k for k in external['secretKeys']}
        env = rendered()
        names = {e['name'] for e in env}
        self.assertEqual(len(names), len(env), 'duplicate apid binding')
        # An intersection alone silently passes when the chart drops a shared name.
        latest = json.loads((HERE / 'waves.json').read_text())['waves'][-1]
        required = {e['name'] for e in latest['env'] + latest['secretEnv']}
        # These shared chart bindings live outside the wave's dynamic lists.
        required.update({'FIRESTORE_DATABASE_ID', 'FIRESTORE_PROJECT', 'OMI_ENV_STAGE', 'REDIS_DB_PORT',
                         'OMI_FLAGS_FIRESTORE_PROJECT', 'OMI_FLAGS_FIRESTORE_DATABASE',
                         'TYPESENSE_HOST', 'TYPESENSE_API_KEY'})
        self.assertFalse(required - names, sorted(required - names))
        shared = set()
        for service in ('backend', 'backend-sync', 'backend-integration'):
            runtime = services[service]
            bindings = {**runtime['env'], **runtime['secrets']}
            bindings['FIRESTORE_PROJECT'] = {'value': prod['data_plane_project']}
            for entry in env:
                name = entry['name']
                if name not in bindings:
                    continue
                shared.add(name)
                source = bindings[name]
                with self.subTest(service=service, name=name):
                    if name == 'TYPESENSE_HOST':
                        # Cloud Run secret vs GKE config map. Only the binding names are comparable.
                        self.assertEqual(source['secret'], name)
                        self.assertEqual(entry['valueFrom']['configMapKeyRef'], {'name': 'prod-omi-backend-config', 'key': name})
                    elif 'secret' in source:
                        ref = entry['valueFrom']['secretKeyRef']
                        self.assertEqual(ref['name'], external['targetSecretName'])
                        key = keys[ref['key']]
                        self.assertEqual(key['remoteKey'], source['secret'])
                        self.assertEqual(key.get('version', 'latest'), source['version'])
                    elif name == 'FIRESTORE_READ_LEVERS':
                        # apid consumes only this subset of the Python rollout object.
                        levers = json.loads(source['value'])
                        actual = json.loads(entry['value'])
                        self.assertEqual(set(actual), set(CONTRACT['levers']['keys']))
                        # Sync does not serve the bookmarked conversation list.
                        if service == 'backend-sync' and 'conversation_list_bookmark' not in levers:
                            del actual['conversation_list_bookmark']
                        self.assertEqual(actual, {k: levers[k] for k in actual})
                    elif name == 'BATCH_ACCOUNT_PRIVACY_WRITER_ENABLED' and service == 'backend-integration':
                        # Integration is not a batch writer. apid follows backend and sync.
                        self.assertEqual(source['value'], 'false')
                        self.assertEqual(entry['value'], 'true')
                    else:
                        self.assertEqual(entry['value'], source.get('value', source.get('default')))
        self.assertEqual(names - shared, UNPAIRED)

    def test_live_routes_have_pythons_environment(self):
        self.assertEqual(env_parity.main(['--check']), 0)

    def test_env_parity_reads_the_chart_as_helm_renders_it(self):
        external = yaml.safe_load((BACKEND / 'charts/backend-secrets/prod_omi_backend_secrets_values.yaml').read_text())
        remote = {k['secretKey']: k['remoteKey'] for k in external['externalSecret']['secretKeys']}
        helm = {}
        for entry in rendered():
            ref = entry.get('valueFrom', {})
            kind = {'secretKeyRef': 'secret', 'configMapKeyRef': 'config map'}.get(next(iter(ref), None), 'literal')
            value = entry['value'] if kind == 'literal' else next(iter(ref.values()))['key']
            helm[entry['name']] = (kind, remote[value] if kind == 'secret' else value)
        del helm['GOMEMLIMIT']
        self.assertEqual({n: (s.kind, s.value) for n, s in env_parity.Inputs().go.items()}, helm)


if __name__ == '__main__':
    unittest.main()
