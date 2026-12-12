from contextlib import redirect_stdout
from io import BytesIO, StringIO
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from scripts.listen_canary_permissions import CHECKS, PROJECT_IAM, ROOT, check_resource, readback
from scripts.listen_canary_routes import SECOND_SLOT

RESOURCE = 'global/urlMaps/custom-domains-49a4'
PERMISSIONS = CHECKS[RESOURCE]


class TestListenCanaryPermissions(unittest.TestCase):
    def test_uses_only_readback_endpoints_and_reports_missing_grants(self):
        with patch(
            'scripts.listen_canary_permissions.open_authenticated',
            side_effect=[BytesIO(b'{}'), BytesIO(b'{"permissions":["compute.urlMaps.get"]}')],
        ) as request:
            result = check_resource(RESOURCE, PERMISSIONS, 'credential')
        read, probe = (call.args[0] for call in request.call_args_list)
        self.assertEqual((read.get_method(), read.full_url), ('GET', f'{ROOT}/{RESOURCE}'))
        self.assertEqual((probe.get_method(), probe.full_url), ('POST', f'{ROOT}/{RESOURCE}/testIamPermissions'))
        self.assertEqual(json.loads(probe.data), {'permissions': list(PERMISSIONS)})
        self.assertEqual(result['status'], 'DENIED')
        self.assertEqual(result['missing'], ['compute.urlMaps.update'])

    def test_missing_resource_is_distinct_from_permission_denial(self):
        with patch(
            'scripts.listen_canary_permissions.open_authenticated',
            side_effect=HTTPError(None, 404, 'missing', {}, None),
        ):
            result = check_resource(RESOURCE, PERMISSIONS, 'credential')
        self.assertEqual(result, {'status': 'NOT_FOUND', 'http_status': 404})

    def test_malformed_payload_is_unverified(self):
        with patch(
            'scripts.listen_canary_permissions.open_authenticated',
            side_effect=[BytesIO(b'{}'), BytesIO(b'{"permissions":"invalid"}')],
        ):
            result = check_resource(RESOURCE, PERMISSIONS, 'credential')
        self.assertEqual(result, {'status': 'UNVERIFIED'})

    def test_scope_covers_both_backend_names_and_their_zonal_negs(self):
        backends = [resource for resource in CHECKS if resource.startswith('global/backendServices/')]
        negs = [resource for resource in CHECKS if '/networkEndpointGroups/' in resource]
        self.assertEqual(len(backends), 2)
        self.assertEqual(len(negs), 8)
        self.assertEqual(sum('slot-b' in resource for resource in negs), 4)

    def test_prepare_permissions_are_each_required_for_readback(self):
        cases = (
            (f'{PROJECT_IAM}:testIamPermissions', 'compute.globalOperations.get', False),
            (f'{SECOND_SLOT}/testIamPermissions', 'compute.backendServices.setSecurityPolicy', True),
        )
        for endpoint, missing, include_slot_b in cases:
            with self.subTest(missing=missing):
                output = StringIO()

                def read(request, *, timeout):
                    if request.get_method() == 'GET':
                        return BytesIO(b'{}')
                    allowed = json.loads(request.data)['permissions']
                    if request.full_url == endpoint:
                        allowed = [permission for permission in allowed if permission != missing]
                    return BytesIO(json.dumps({'permissions': allowed}).encode())

                with (
                    patch(
                        'scripts.listen_canary_permissions.subprocess.run', return_value=SimpleNamespace(stdout='token')
                    ),
                    patch('scripts.listen_canary_permissions.open_authenticated', side_effect=read),
                    redirect_stdout(output),
                ):
                    self.assertFalse(readback(include_slot_b=include_slot_b))
                receipt = json.loads(output.getvalue())
                self.assertEqual(receipt['status'], 'REFUSED')
                self.assertEqual(
                    [row['missing'] for row in receipt['resources'] if row['status'] == 'DENIED'], [[missing]]
                )
