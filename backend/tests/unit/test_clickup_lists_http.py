from unittest import TestCase
from unittest.mock import AsyncMock, patch

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient

from routers import task_integrations as ti
from utils import task_integrations_ops as ops


class ClickUpListsTest(TestCase):
    def pick(self, *responses):
        data = {'connected': True, 'access_token': 'fixture'}
        self.urls = []

        def respond(request):
            self.urls.append((request.method, str(request.url), request.headers.get('Authorization')))
            body = responses[len(self.urls) - 1]
            return httpx.Response(body) if isinstance(body, int) else httpx.Response(200, json=body)

        app = FastAPI()
        app.include_router(ti.router)
        app.dependency_overrides[ti.auth.get_current_user_uid] = lambda: 'user'
        with (
            patch.object(ti, 'run_blocking', AsyncMock(return_value=data)),
            patch.object(ti, 'ensure_valid_oauth_token', AsyncMock(return_value=data)),
            patch.object(
                ops, 'get_http_client', return_value=httpx.AsyncClient(transport=httpx.MockTransport(respond))
            ),
            TestClient(app) as client,
        ):
            return client.get('/v1/task-integrations/clickup/lists/s')

    def test_second_page(self):
        items = [{'id': str(i)} for i in range(101)]
        result = self.pick({'lists': items[:100]}, {'lists': items[100:]}, {'folders': []})
        self.assertEqual(result.json(), {'lists': items})
        self.assertTrue(self.urls[1][1].endswith('/list?archived=false&page=1'))

    def test_empty(self):
        self.assertEqual(self.pick({'lists': []}, {'folders': []}).json(), {'lists': []})
        self.assertEqual(len(self.urls), 2)

    def test_folder_only(self):
        item = {'id': 'a', 'name': 'Inbox'}
        folders = [{'id': 'f', 'lists': [item]}, {'id': 'empty', 'lists': []}]
        self.assertEqual(self.pick({'lists': []}, {'folders': folders}).json(), {'lists': [item]})
        self.assertEqual(len(self.urls), 2)

    def test_mixed_first_occurrence_wins(self):
        first = {'id': '1', 'name': 'Original', 'folder': {'hidden': True}}
        folders = [{'id': 'a', 'lists': [{'id': 1}, {'id': '2'}]}, {'id': 'b'}, {'id': 'b'}]
        result = self.pick({'lists': [first]}, {'folders': folders}, {'lists': [{'id': '2'}, {'id': '3'}]})
        self.assertEqual(result.json(), {'lists': [first, {'id': '2'}, {'id': '3'}]})
        paths = ['space/s/list', 'space/s/folder', 'folder/b/list']
        expected = [
            (
                'GET',
                f'https://api.clickup.com/api/v2/{p}?archived=false' + ('&page=0' if p.endswith('/list') else ''),
                'fixture',
            )
            for p in paths
        ]
        self.assertEqual(self.urls, expected)

    def test_partial_failure(self):
        direct = {'lists': [{'id': '1'}]}
        for status, replies in [(503, [503]), (429, [{'folders': [{'id': 'f'}]}, 429]), (502, [{}])]:
            with self.subTest(status=status):
                result = self.pick(direct, *replies)
                self.assertEqual(result.status_code, status)
                self.assertNotIn('lists', result.json())

    def test_missing_embeddings_are_bounded(self):
        folders = [{'id': str(i)} for i in range(100)]
        result = self.pick({'lists': []}, {'folders': folders}, *[{'lists': []}] * 100)
        self.assertEqual(result.status_code, 502)
        self.assertLessEqual(len(self.urls), 12)

    def test_total_pagination_requests_are_capped(self):
        full_page = {'lists': [{'id': str(i)} for i in range(100)]}
        folders = [{'id': f'f{i}'} for i in range(10)]
        result = self.pick(
            {'lists': []},
            {'folders': folders},
            *[full_page] * 60,
        )
        self.assertEqual(result.status_code, 502)
        self.assertLessEqual(len(self.urls), 25)
