from contextlib import redirect_stdout
from io import BytesIO, StringIO
import json
import os
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, unquote, urlsplit

from scripts.listen_canary_permissions import CHECKS, PROJECT_IAM, ROOT, check_resource, main, readback
from scripts.listen_canary_routes import SECOND_SLOT

RESOURCE = 'global/urlMaps/custom-domains-49a4'
PERMISSIONS = CHECKS[RESOURCE]
BUCKET = 'listen-decision-bucket'
OBJECT_PERMISSIONS = ['storage.objects.get', 'storage.objects.update', 'storage.objects.delete']
BUCKET_PERMISSIONS = ['storage.objects.list', 'storage.objects.create']


def response(payload, status=200):
    stream = BytesIO(json.dumps(payload).encode())
    stream.status = status
    return stream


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


class TestDecisionBucketReadback(unittest.TestCase):
    def probe(self, *, overrides=None, bucket=BUCKET):
        output = StringIO()
        requests = []
        results = [
            response({'kind': 'storage#testIamPermissionsResponse'}),
            response({'permissions': ['storage.objects.get']}),
            response({'permissions': []}),
        ]
        for index, result in (overrides or {}).items():
            results[index] = result

        def open_request(request, *, timeout):
            if urlsplit(request.full_url).hostname == 'storage.googleapis.com':
                requests.append(request)
                result = results[len(requests) - 1]
                if isinstance(result, Exception):
                    raise result
                return result
            if request.get_method() == 'POST':
                return response(json.loads(request.data))
            return response({})

        with (
            patch.dict(os.environ, {'LISTEN_CANARY_DECISION_BUCKET': bucket} if bucket is not None else {}, clear=True),
            patch('scripts.listen_canary_permissions.subprocess.run', return_value=SimpleNamespace(stdout='token')),
            patch('scripts.listen_canary_permissions.open_authenticated', side_effect=open_request),
            redirect_stdout(output),
        ):
            code = main()
        return code, json.loads(output.getvalue()), requests

    def test_exact_bucket_and_object_queries_and_receipt(self):
        code, receipt, requests = self.probe()
        self.assertEqual(code, 0)
        self.assertEqual(receipt['status'], 'ALLOWED')
        self.assertEqual(len(requests), 3)
        for request, path, permissions in zip(
            requests,
            (
                '',
                '/o/listen-canary%2Fadmission%2Fv1%2Fpermission-probe.json',
                '/o/listen-canary%2Fpermission-probe.json',
            ),
            (BUCKET_PERMISSIONS, OBJECT_PERMISSIONS, OBJECT_PERMISSIONS),
        ):
            url = urlsplit(request.full_url)
            self.assertEqual(url.scheme, 'https')
            self.assertEqual(url.path, f'/storage/v1/b/{BUCKET}{path}/iam/testPermissions')
            self.assertEqual(parse_qs(url.query), {'permissions': permissions})
            self.assertEqual(request.get_method(), 'GET')
            self.assertEqual(request.get_header('Authorization'), 'Bearer token')
        bucket, inside, outside = receipt['storage']
        self.assertEqual(bucket['scope'], 'bucket')
        self.assertEqual(bucket['denied'], sorted(BUCKET_PERMISSIONS))
        self.assertEqual(inside['allowed'], [OBJECT_PERMISSIONS[0]])
        self.assertEqual(inside['denied'], sorted(OBJECT_PERMISSIONS[1:]))
        self.assertEqual(outside['denied'], sorted(OBJECT_PERMISSIONS))
        for row, request in zip((inside, outside), requests[1:]):
            object_name = urlsplit(request.full_url).path.split('/')[6]
            self.assertEqual(row['resource'], f'gs://{BUCKET}/{unquote(object_name)}')
            self.assertEqual(row['fixture_existence'], 'UNVERIFIED_BY_TEST_IAM_PERMISSIONS')
        self.assertTrue(all(row['status'] == 'MATCH' for row in receipt['storage']))

    def test_unexpected_allow_or_denial_refuses_readback(self):
        cases = [(0, [permission]) for permission in BUCKET_PERMISSIONS]
        cases += [(1, [])]
        cases += [(1, [OBJECT_PERMISSIONS[0], permission]) for permission in OBJECT_PERMISSIONS[1:]]
        cases += [(2, [permission]) for permission in OBJECT_PERMISSIONS]
        for index, allowed in cases:
            with self.subTest(index=index, allowed=allowed):
                code, receipt, _ = self.probe(overrides={index: response({'permissions': allowed})})
                self.assertEqual(code, 1)
                self.assertEqual(receipt['status'], 'REFUSED')
                self.assertEqual(receipt['storage'][index]['status'], 'UNEXPECTED')

    def test_unknown_results_refuse_at_each_scope(self):
        for index in range(3):
            for payload in ({}, [], {'permissions': None}, {'permissions': ['wrong']}, {'permissions': [17]}):
                with self.subTest(index=index, payload=payload):
                    code, receipt, _ = self.probe(overrides={index: response(payload)})
                    self.assertEqual(code, 1)
                    self.assertEqual(receipt['storage'][index]['status'], 'UNVERIFIED')
        for result in (response({'permissions': []}, status=201), HTTPError(None, 400, 'invalid', {}, None)):
            code, receipt, _ = self.probe(overrides={0: result})
            self.assertEqual(code, 1)
            self.assertEqual(receipt['storage'][0]['status'], 'UNVERIFIED')

    def test_empty_fixture_response_cannot_prove_existence(self):
        empty = {'kind': 'storage#testIamPermissionsResponse'}
        code, receipt, _ = self.probe(overrides={1: response(empty), 2: response(empty)})
        self.assertEqual(code, 1)
        _, inside, outside = receipt['storage']
        self.assertEqual(inside['status'], 'UNEXPECTED')
        self.assertEqual(outside['status'], 'MATCH')
        self.assertEqual(outside['fixture_existence'], 'UNVERIFIED_BY_TEST_IAM_PERMISSIONS')

    def test_unset_or_malformed_bucket_refuses_without_probe(self):
        for bucket in (None, '', 's3', ' spaces', 'UPPER', 'name/other', 'a' * 64, 'a..b', '192.0.2.1', 'goog-bucket'):
            with self.subTest(bucket=bucket):
                code, receipt, requests = self.probe(bucket=bucket)
                self.assertEqual(code, 1)
                self.assertEqual(receipt['status'], 'REFUSED')
                self.assertEqual(requests, [])
