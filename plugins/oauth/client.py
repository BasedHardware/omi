import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from typing import Any, List, Optional

import requests

DEFAULT_TIMEOUT = 10.0


def _safe_json(resp: requests.Response) -> dict:
    try:
        data = resp.json()
        if isinstance(data, dict):
            return data
        return {"data": data}
    except Exception:
        return {"message": "Non-JSON response"}


# """
#    Models
# """


class NotionDatabasePropertyModel:
    def __init__(
        self,
        id: str = "",
        name: str = "",
        property_type: str = "",
    ) -> None:
        self.id = id
        self.name = name
        self.property_type = property_type

    @classmethod
    def from_dict(cls, data: dict) -> "NotionDatabasePropertyModel":
        if not isinstance(data, dict):
            return cls("", "", "")
        return cls(
            id=str(data.get("id", "") or ""),
            name=str(data.get("name", "") or ""),
            property_type=str(data.get("type", "") or ""),
        )


class NotionDatabaseModel:
    def __init__(
        self,
    ) -> None:
        self.id = ""
        self.properties = []

    @classmethod
    def from_dict(cls, data: dict) -> "NotionDatabaseModel":
        model = cls()
        if not isinstance(data, dict):
            return model
        model.id = str(data.get("id", "") or "")

        # properties
        properties: List[NotionDatabasePropertyModel] = []
        raw_properties = data.get("properties")
        if isinstance(raw_properties, dict):
            for prop in raw_properties.values():
                if isinstance(prop, dict):
                    properties.append(NotionDatabasePropertyModel.from_dict(prop))
        model.properties = properties

        return model

    @classmethod
    def multi_from_dict(cls, data: Any) -> List["NotionDatabaseModel"]:
        model = []
        if not isinstance(data, list):
            return model
        for item in data:
            if isinstance(item, dict):
                model.append(NotionDatabaseModel.from_dict(item))

        return model


class NotionOAuthModel:
    def __init__(
        self,
    ) -> None:
        self.access_token = ""

    @classmethod
    def from_dict(cls, data: dict) -> "NotionOAuthModel":
        model = cls()
        if isinstance(data, dict):
            model.access_token = str(data.get("access_token", "") or "")
        return model


# """
#    Client
# """


class NotionClient:
    """
    Implementation of the Notion APIs.

    This abstract class provides a Python interface to all Notion APIs.
    """

    def __init__(
        self,
        oauth_client_id="",
        oauth_client_secret="",
        oauth_redirect_uri="",
        auth_url="",
    ) -> None:
        self.oauth_client_id = oauth_client_id
        self.oauth_client_secret = oauth_client_secret
        self.oauth_redirect_uri = oauth_redirect_uri
        self.auth_url = auth_url

    def _state_mac(self, payload: str) -> str:
        """Integrity MAC over a stored state record (never over the uid alone)."""
        return hmac.new(
            (self.oauth_client_secret or "").encode("utf-8"),
            payload.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()

    @staticmethod
    def _browser_digest(browser: str) -> str:
        return hashlib.sha256(browser.encode("utf-8")).hexdigest()

    def issue_state_token(self, uid: str, browser: str, grant: dict, ttl: int) -> str:
        """Issue a single-use OAuth state bound to ``uid`` and ``browser``, expiring after ``ttl`` seconds.

        The state is a random token; the record it names lives server-side and
        carries the uid, a digest of the browser's secret, the setup link's
        ``grant``, an issue time and the expiry, MAC-protected for integrity.
        Two issues for the same uid never produce the same state, and the record
        is consumable exactly once (the store removes it atomically).
        """
        import db

        random_part = secrets.token_urlsafe(32)
        token = random_part + "." + self._state_mac(f"browser:{random_part}:{browser}")
        record = json.dumps(
            {"uid": uid, "browser": self._browser_digest(browser), "grant": grant, "created_at": int(time.time()), "ttl": ttl},
            sort_keys=True,
            separators=(",", ":"),
        )
        db.store_notion_state_token(token, f"{record}.{self._state_mac(record)}", ttl)
        return token

    def consume_state_token(self, state: str, browser: str) -> Optional[dict]:
        """Atomically consume a state this server issued, returning its record (``uid`` and ``grant``).

        Returns None when the state was never issued here, already consumed,
        expired (its record aged out of the store), issued to another browser,
        or its record fails the integrity check.
        """
        if not state or not browser or not self.oauth_client_secret:
            return None
        # Check the browser before GETDEL so a different browser cannot spend the state.
        random_part, _, signature = state.partition(".")
        expected = self._state_mac(f"browser:{random_part}:{browser}")
        if not hmac.compare_digest(signature.encode(), expected.encode()):
            return None
        import db

        raw = db.consume_notion_state_token(state)
        if not raw:
            return None
        record_json, sep, mac = raw.rpartition(".")
        if not sep or not record_json:
            return None
        if not hmac.compare_digest(self._state_mac(record_json), mac):
            return None
        try:
            record = json.loads(record_json)
        except ValueError:
            return None
        if not isinstance(record, dict) or not record.get("uid"):
            return None
        if not hmac.compare_digest(str(record.get("browser")), self._browser_digest(browser)):
            return None
        return record

    def get_oauth_url(self, uid: str, browser: str, grant: dict, ttl: int):
        state = self.issue_state_token(uid, browser, grant, ttl)
        return f"{self.auth_url}&state={requests.utils.quote(state, safe='')}"

    def get_database(self, database_id: str, access_token: str, timeout: float = DEFAULT_TIMEOUT):
        resp: requests.Response
        try:
            resp = requests.get(
                f'https://api.notion.com/v1/databases/{database_id}',
                headers={
                    'Authorization': f'Bearer {access_token}',
                    'Content-Type': 'application/json',
                    'Accept': 'application/json',
                    'Notion-Version': '2022-06-28',
                },
                timeout=timeout,
            )
        except requests.RequestException as e:
            err_code = type(e).__name__
            return {
                "error": {
                    "status": 500,
                    "code": err_code,
                    "message": f"Request failed: {err_code}",
                },
            }

        if resp.status_code != 200:
            resp_json = _safe_json(resp)
            print(f"Error: HTTP_{resp.status_code}")
            return {
                "error": {
                    "status": resp.status_code,
                    "code": resp_json.get("code", "") if isinstance(resp_json, dict) else "",
                    "message": resp_json.get("message", "") if isinstance(resp_json, dict) else "",
                },
            }

        return {"result": NotionDatabaseModel.from_dict(_safe_json(resp))}

    def get_access_token(self, code: str, timeout: float = DEFAULT_TIMEOUT):
        client_id = self.oauth_client_id
        client_secret = self.oauth_client_secret
        redirect_uri = self.oauth_redirect_uri

        # encode in base 64
        encoded = base64.b64encode(f"{client_id}:{client_secret}".encode()).decode()

        data = {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": redirect_uri,
        }
        try:
            resp = requests.post(
                "https://api.notion.com/v1/oauth/token",
                headers={
                    "Authorization": f"Basic {encoded}",
                    "Accept": "application/json",
                    "Content-Type": "application/json",
                    'Notion-Version': '2022-06-28',
                },
                json=data,
                timeout=timeout,
            )
        except requests.RequestException as e:
            err_code = type(e).__name__
            return {
                "error": {
                    "status": 500,
                    "code": err_code,
                    "message": f"Request failed: {err_code}",
                },
            }

        if resp.status_code != 200:
            resp_json = _safe_json(resp)
            print(f"Error: HTTP_{resp.status_code}")
            return {
                "error": {
                    "status": resp.status_code,
                    "code": resp_json.get("code", "") if isinstance(resp_json, dict) else "",
                    "message": resp_json.get("message", "") if isinstance(resp_json, dict) else "",
                },
            }

        return {"result": NotionOAuthModel.from_dict(_safe_json(resp))}

    def get_databases_edited_time_desc(self, access_token: str, timeout: float = DEFAULT_TIMEOUT):
        data = {
            "filter": {"value": "database", "property": "object"},
            "sort": {"direction": "descending", "timestamp": "last_edited_time"},
        }
        try:
            resp = requests.post(
                "https://api.notion.com/v1/search",
                headers={
                    'Authorization': f'Bearer {access_token}',
                    'Content-Type': 'application/json',
                    'Accept': 'application/json',
                    'Notion-Version': '2022-06-28',
                },
                json=data,
                timeout=timeout,
            )
        except requests.RequestException as e:
            err_code = type(e).__name__
            return {
                "error": {
                    "status": 500,
                    "code": err_code,
                    "message": f"Request failed: {err_code}",
                },
            }

        if resp.status_code != 200:
            resp_json = _safe_json(resp)
            print(f"Error: HTTP_{resp.status_code}")
            return {
                "error": {
                    "status": resp.status_code,
                    "code": resp_json.get("code", "") if isinstance(resp_json, dict) else "",
                    "message": resp_json.get("message", "") if isinstance(resp_json, dict) else "",
                },
            }

        resp_json = _safe_json(resp)
        results = resp_json.get("results", []) if isinstance(resp_json, dict) else []
        return {"result": NotionDatabaseModel.multi_from_dict(results)}


client = NotionClient(
    oauth_client_id=os.getenv('NOTION_OAUTH_CLIENT_ID'),
    oauth_client_secret=os.getenv('NOTION_OAUTH_CLIENT_SECRET'),
    oauth_redirect_uri=os.getenv('NOTION_OAUTH_REDIRECT_URI'),
    auth_url=os.getenv('NOTION_AUTH_URL'),
)


def get_notion():
    return client
