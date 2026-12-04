from io import BytesIO
import json
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from scripts.listen_canary_permissions import CHECKS, ROOT, check_resource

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
