import os
import requests
import asyncio
from typing import Optional, List, Dict, Callable, Any
from dotenv import load_dotenv

load_dotenv()


class GitHubClient:
    """Handles GitHub API interactions."""

    DEFAULT_TIMEOUT = (5.0, 15.0)

    def __init__(self, timeout=None):
        self.client_id = os.getenv("GITHUB_CLIENT_ID")
        self.client_secret = os.getenv("GITHUB_CLIENT_SECRET")
        self.api_base = "https://api.github.com"
        self.timeout = timeout or self.DEFAULT_TIMEOUT

    def get_authorization_url(self, redirect_uri: str, state: str) -> str:
        """
        Generate GitHub OAuth authorization URL.
        Scopes: repo (for creating issues in public/private repos)
        """
        scopes = "repo"
        auth_url = (
            f"https://github.com/login/oauth/authorize?"
            f"client_id={self.client_id}&"
            f"redirect_uri={redirect_uri}&"
            f"scope={scopes}&"
            f"state={state}"
        )
        return auth_url

    def exchange_code_for_token(self, code: str) -> dict:
        """
        Exchange authorization code for access token.
        Returns token data including access_token.
        """
        try:
            response = requests.post(
                "https://github.com/login/oauth/access_token",
                headers={"Accept": "application/json"},
                data={
                    "client_id": self.client_id,
                    "client_secret": self.client_secret,
                    "code": code
                },
                timeout=self.timeout
            )

            if response.status_code == 200:
                token_data = response.json()
                if "access_token" in token_data:
                    return token_data
                else:
                    raise Exception("No access token in token exchange response")
            else:
                raise Exception(f"Token exchange failed: {response.status_code}")

        except Exception as e:
            print(f"[ERROR] Token exchange error: {e}")
            raise

    def get_user_info(self, access_token: str) -> dict:
        """Get authenticated user's GitHub info."""
        try:
            response = requests.get(
                f"{self.api_base}/user",
                headers={
                    "Authorization": f"Bearer {access_token}",
                    "Accept": "application/vnd.github.v3+json"
                },
                timeout=self.timeout
            )

            if response.status_code == 200:
                return response.json()
            else:
                raise Exception(f"Failed to get user info: {response.status_code}")

        except Exception as e:
            print(f"[ERROR] Error getting user info: {e}")
            raise

    def _get_paginated(
        self,
        access_token: str,
        path: str,
        params: Dict,
        resource: str,
        project: Callable[[Dict], Any],
        max_pages: int = 10,
    ) -> List[Any]:
        """
        Fetch every page of a GitHub list endpoint by following `next` links,
        mapping each item through `project`. Raises on any page or item
        failure, so callers can tell it from an empty list.
        """
        try:
            items = []
            page = 1

            while page <= max_pages:
                response = requests.get(
                    f"{self.api_base}{path}",
                    headers={
                        "Authorization": f"Bearer {access_token}",
                        "Accept": "application/vnd.github.v3+json"
                    },
                    params={**params, "page": page},
                    timeout=self.timeout
                )

                if response.status_code != 200:
                    raise Exception(f"Could not fetch {resource}: {response.status_code}")

                items.extend(project(item) for item in response.json())

                if "next" not in response.links:
                    break

                page += 1

            return items

        except Exception as e:
            print(f"[WARN] Error fetching {resource}: {e}")
            raise

    def list_user_repos(self, access_token: str, per_page: int = 100) -> List[Dict]:
        """
        List all repositories the user has access to (owned + collaborator).
        Returns list of {name, full_name, owner, private, description}
        """
        return self._get_paginated(
            access_token,
            "/user/repos",
            {"per_page": per_page, "sort": "updated"},
            "repositories",
            lambda repo: {
                "name": repo["name"],
                "full_name": repo["full_name"],
                "owner": repo["owner"]["login"],
                "private": repo["private"],
                "description": repo.get("description", ""),
                "url": repo["html_url"]
            },
        )

    def get_repo_labels(self, access_token: str, repo_full_name: str) -> List[str]:
        """
        Fetch all labels from a repository.
        Returns list of label names, or [] on failure: labels only decorate a
        new issue, so they must not stop it from being created.
        """
        try:
            return self._get_paginated(
                access_token,
                f"/repos/{repo_full_name}/labels",
                {"per_page": 100},
                "labels",
                lambda label: label["name"],
            )
        except Exception:
            return []
    
    async def create_issue(
        self,
        access_token: str,
        repo_full_name: str,
        title: str,
        body: str,
        labels: Optional[List[str]] = None
    ) -> Optional[dict]:
        """
        Create an issue in the specified repository.
        repo_full_name: "owner/repo"
        Returns issue data if successful.
        """
        try:
            issue_data = {
                "title": title,
                "body": body
            }

            if labels:
                issue_data["labels"] = labels

            response = requests.post(
                f"{self.api_base}/repos/{repo_full_name}/issues",
                headers={
                    "Authorization": f"Bearer {access_token}",
                    "Accept": "application/vnd.github.v3+json"
                },
                json=issue_data,
                timeout=self.timeout
            )

            if response.status_code == 201:
                issue = response.json()
                return {
                    "success": True,
                    "issue_number": issue["number"],
                    "issue_url": issue["html_url"],
                    "title": issue["title"]
                }
            else:
                error_msg = response.json().get("message", f"HTTP {response.status_code}")
                print(f"[ERROR] GitHub API error: {response.status_code} - {error_msg}")
                return {
                    "success": False,
                    "error": f"GitHub API error: {error_msg}"
                }

        except Exception as e:
            print(f"[ERROR] Error creating issue: {e}")
            import traceback
            traceback.print_exc()
            return {
                "success": False,
                "error": "Failed to create issue"
            }

    @staticmethod
    def _error_message(response) -> str:
        """Extract GitHub's error message from a non-2xx response."""
        try:
            message = response.json().get("message")
        except Exception:
            message = None
        return message or getattr(response, "text", "") or "Unknown error"

    async def list_issues(
        self,
        access_token: str,
        repo_full_name: str,
        state: str = "open",
        per_page: int = 10,
        max_pages: int = 5
    ) -> Dict:
        """
        List issues in a repository.
        Returns {"issues": [...]} on success, or
        {"error": str, "status": int|None} on failure so callers can
        distinguish an empty repository from an API error.

        GitHub's issues endpoint also returns pull requests. Pages are
        fetched with headroom and pull requests are filtered locally until
        `per_page` issues are collected (bounded by `max_pages`), so pull
        requests cannot starve the requested limit.
        """
        issues = []
        page = 1
        # Fetch extra headroom per page: pull requests share this endpoint
        # and are filtered out below.
        page_size = min(max(per_page, 1) * 2, 100)

        try:
            while len(issues) < per_page and page <= max_pages:
                response = await asyncio.to_thread(
                    requests.get,
                    f"{self.api_base}/repos/{repo_full_name}/issues",
                    headers={
                        "Authorization": f"Bearer {access_token}",
                        "Accept": "application/vnd.github.v3+json"
                    },
                    params={
                        "state": state,
                        "per_page": page_size,
                        "sort": "created",
                        "direction": "desc",
                        "page": page
                    },
                    timeout=self.timeout
                )

                if response.status_code != 200:
                    error_msg = self._error_message(response)
                    print(f"[ERROR] Error listing issues: {response.status_code} - {error_msg}")
                    return {
                        "error": f"GitHub API error ({response.status_code}): {error_msg}",
                        "status": response.status_code
                    }

                for issue in response.json():
                    if "pull_request" in issue:  # Filter out PRs
                        continue
                    issues.append({
                        "number": issue["number"],
                        "title": issue["title"],
                        "state": issue["state"],
                        "body": issue.get("body", ""),
                        "labels": [
                            label["name"]
                            for label in (issue.get("labels") or [])
                            if isinstance(label, dict) and "name" in label
                        ],
                        "url": issue["html_url"],
                        "created_at": issue["created_at"],
                        "user": issue["user"]["login"] if isinstance(issue.get("user"), dict) and "login" in issue["user"] else None
                    })
                    if len(issues) >= per_page:
                        break

                if "next" not in response.links:
                    break

                page += 1

            return {"issues": issues}

        except Exception as e:
            print(f"[ERROR] Error listing issues: {e}")
            return {"error": f"Failed to list issues: {e}", "status": None}

    def get_issue(
        self,
        access_token: str,
        repo_full_name: str,
        issue_number: int
    ) -> Dict:
        """
        Get details of a specific issue.
        Returns {"issue": {...}} on success, or
        {"error": str, "status": int|None} on failure (including 404) so
        callers can distinguish "not found" from auth/rate-limit errors.
        """
        try:
            response = requests.get(
                f"{self.api_base}/repos/{repo_full_name}/issues/{issue_number}",
                headers={
                    "Authorization": f"Bearer {access_token}",
                    "Accept": "application/vnd.github.v3+json"
                },
                timeout=self.timeout
            )

            if response.status_code == 200:
                issue = response.json()
                return {
                    "issue": {
                        "number": issue["number"],
                        "title": issue["title"],
                        "state": issue["state"],
                        "body": issue.get("body", ""),
                        "labels": [
                            label["name"]
                            for label in (issue.get("labels") or [])
                            if isinstance(label, dict) and "name" in label
                        ],
                        "url": issue["html_url"],
                        "created_at": issue["created_at"],
                        "updated_at": issue["updated_at"],
                        "user": issue["user"]["login"] if isinstance(issue.get("user"), dict) and "login" in issue["user"] else None,
                        "assignees": [
                            a["login"]
                            for a in (issue.get("assignees") or [])
                            if isinstance(a, dict) and "login" in a
                        ],
                        "comments": issue.get("comments", 0)
                    }
                }
            else:
                error_msg = self._error_message(response)
                print(f"[ERROR] Error getting issue: {response.status_code} - {error_msg}")
                return {
                    "error": f"GitHub API error ({response.status_code}): {error_msg}",
                    "status": response.status_code
                }

        except Exception as e:
            print(f"[ERROR] Error getting issue: {e}")
            return {"error": f"Failed to get issue: {e}", "status": None}

    def add_issue_comment(
        self,
        access_token: str,
        repo_full_name: str,
        issue_number: int,
        body: str
    ) -> Optional[Dict]:
        """
        Add a comment to an issue.
        Returns comment data if successful.
        """
        try:
            response = requests.post(
                f"{self.api_base}/repos/{repo_full_name}/issues/{issue_number}/comments",
                headers={
                    "Authorization": f"Bearer {access_token}",
                    "Accept": "application/vnd.github.v3+json"
                },
                json={"body": body},
                timeout=self.timeout
            )

            if response.status_code == 201:
                comment = response.json()
                return {
                    "success": True,
                    "comment_id": comment["id"],
                    "comment_url": comment["html_url"]
                }
            else:
                error_msg = response.json().get("message", f"HTTP {response.status_code}")
                print(f"[ERROR] GitHub API error: {response.status_code} - {error_msg}")
                return {
                    "success": False,
                    "error": f"GitHub API error: {error_msg}"
                }

        except Exception as e:
            print(f"[ERROR] Error adding comment: {e}")
            return {
                "success": False,
                "error": "Failed to add comment"
            }

    def get_repo_labels_with_details(
        self,
        access_token: str,
        repo_full_name: str
    ) -> List[Dict]:
        """
        Fetch all labels from a repository with full details.
        Returns list of label dicts with name, color, description.
        """
        return self._get_paginated(
            access_token,
            f"/repos/{repo_full_name}/labels",
            {"per_page": 100},
            "labels",
            lambda label: {
                "name": label["name"],
                "color": label["color"],
                "description": label.get("description", "")
            },
        )

    def get_repo_permissions(self, access_token: str, repo_full_name: str) -> Optional[Dict]:
        """
        Get repository permissions for the authenticated user.
        Returns permissions dict (admin/push/pull) if successful.
        """
        try:
            response = requests.get(
                f"{self.api_base}/repos/{repo_full_name}",
                headers={
                    "Authorization": f"Bearer {access_token}",
                    "Accept": "application/vnd.github.v3+json"
                },
                timeout=self.timeout
            )

            if response.status_code == 200:
                repo = response.json()
                return repo.get("permissions", {})
            else:
                error_msg = None
                try:
                    error_msg = response.json().get("message")
                except Exception:
                    error_msg = f"HTTP {response.status_code}"
                print(f"[WARN] Could not fetch repo permissions: {response.status_code} - {error_msg}")
                return {
                    "_error": error_msg or "Unknown error",
                    "_status": response.status_code
                }

        except Exception as e:
            print(f"[WARN] Error fetching repo permissions: {e}")
            return None

