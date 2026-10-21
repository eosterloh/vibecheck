"""GitHub App client. Tests use MemoryGitHub; live installs use RestGitHub once credentials exist."""

from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable

import httpx

from .config import NotConfigured, Settings

API = "https://api.github.com"

# Least privilege for install. Documented again in SETUP.md.
APP_PERMISSIONS: dict[str, str] = {
    "contents": "read",
    "pull_requests": "write",
    "checks": "write",
    "issues": "write",
    "deployments": "read",
    "metadata": "read",
}
APP_EVENTS: tuple[str, ...] = ("pull_request", "issue_comment", "deployment_status", "installation")
CHECK_NAME = "evalbot"


class GitHubError(Exception):
    pass


@dataclass
class Comment:
    id: int
    body: str
    pr: int | None = None
    issue: int | None = None


@dataclass
class CheckRun:
    id: int
    name: str
    sha: str
    status: str
    conclusion: str | None
    title: str
    summary: str


@dataclass
class Pull:
    number: int
    title: str
    body: str
    head: str
    base: str
    head_sha: str
    comments: list[Comment] = field(default_factory=list)
    merged: bool = False


@runtime_checkable
class Hub(Protocol):
    def bind(self, installation_id: int | None) -> GitHub: ...


class GitHub(Protocol):
    def list_files(self, repo: str, ref: str) -> list[str]: ...

    def read_file(self, repo: str, ref: str, path: str) -> str | None: ...

    def branch_from(self, repo: str, name: str, from_ref: str) -> None: ...

    def write_file(self, repo: str, ref: str, path: str, content: str, message: str) -> str: ...

    def open_pull(self, repo: str, *, title: str, head: str, base: str, body: str) -> Pull: ...

    def pulls(self, repo: str) -> list[Pull]: ...

    def pull(self, repo: str, number: int) -> Pull: ...

    def upsert_comment(self, repo: str, pr: int, body: str, *, marker: str) -> Comment: ...

    def open_issue(self, repo: str, *, title: str, body: str) -> int: ...

    def upsert_check(
        self,
        repo: str,
        sha: str,
        *,
        status: str,
        conclusion: str | None,
        title: str,
        summary: str,
    ) -> CheckRun: ...

    def checks_for(self, repo: str, sha: str) -> list[CheckRun]: ...

    def merge(self, repo: str, number: int) -> None: ...


def app_jwt(app_id: str, private_key_pem: str, *, now: int | None = None) -> str:
    import jwt

    issued = int(time.time()) if now is None else now
    payload = {"iat": issued - 60, "exp": issued + 8 * 60, "iss": app_id}
    token = jwt.encode(payload, private_key_pem, algorithm="RS256")
    return token if isinstance(token, str) else token.decode()


class MemoryGitHub:
    """In-memory repo, used by tests and the local end-to-end flow."""

    def __init__(self) -> None:
        self.files: dict[str, dict[str, dict[str, str]]] = {}
        self.shas: dict[tuple[str, str], str] = {}
        self._pulls: dict[str, list[Pull]] = {}
        self._checks: dict[str, list[CheckRun]] = {}
        self.issues: dict[str, list[tuple[int, str, str]]] = {}
        self._pr_seq = 0
        self._comment_seq = 0
        self._check_seq = 0
        self._issue_seq = 0

    def seed(self, repo: str, ref: str, files: dict[str, str], *, sha: str = "abc123") -> None:
        self.files.setdefault(repo, {})[ref] = dict(files)
        self.shas[(repo, ref)] = sha

    def list_files(self, repo: str, ref: str) -> list[str]:
        return sorted(self.files.get(repo, {}).get(ref, {}))

    def read_file(self, repo: str, ref: str, path: str) -> str | None:
        return self.files.get(repo, {}).get(ref, {}).get(path)

    def branch_from(self, repo: str, name: str, from_ref: str) -> None:
        self.files[repo][name] = dict(self.files[repo][from_ref])
        self.shas[(repo, name)] = self.shas[(repo, from_ref)]

    def write_file(self, repo: str, ref: str, path: str, content: str, message: str) -> str:
        del message
        self.files[repo][ref][path] = content
        sha = hashlib.sha256(f"{ref}:{path}:{content}".encode()).hexdigest()[:12]
        self.shas[(repo, ref)] = sha
        return sha

    def open_pull(self, repo: str, *, title: str, head: str, base: str, body: str) -> Pull:
        self._pr_seq += 1
        pull = Pull(
            number=self._pr_seq,
            title=title,
            body=body,
            head=head,
            base=base,
            head_sha=self.shas[(repo, head)],
        )
        self._pulls.setdefault(repo, []).append(pull)
        return pull

    def pulls(self, repo: str) -> list[Pull]:
        return list(self._pulls.get(repo, []))

    def pull(self, repo: str, number: int) -> Pull:
        for pull in self._pulls.get(repo, []):
            if pull.number == number:
                pull.head_sha = self.shas.get((repo, pull.head), pull.head_sha)
                return pull
        raise GitHubError(f"no pull {number} on {repo}")

    def upsert_comment(self, repo: str, pr: int, body: str, *, marker: str) -> Comment:
        pull = self.pull(repo, pr)
        for comment in pull.comments:
            if marker in comment.body:
                comment.body = body
                return comment
        self._comment_seq += 1
        comment = Comment(id=self._comment_seq, body=body, pr=pr)
        pull.comments.append(comment)
        return comment

    def open_issue(self, repo: str, *, title: str, body: str) -> int:
        self._issue_seq += 1
        self.issues.setdefault(repo, []).append((self._issue_seq, title, body))
        return self._issue_seq

    def upsert_check(
        self,
        repo: str,
        sha: str,
        *,
        status: str,
        conclusion: str | None,
        title: str,
        summary: str,
    ) -> CheckRun:
        for existing in self._checks.get(repo, []):
            if existing.sha == sha and existing.name == CHECK_NAME:
                existing.status = status
                existing.conclusion = conclusion
                existing.title = title
                existing.summary = summary
                return existing
        self._check_seq += 1
        run = CheckRun(self._check_seq, CHECK_NAME, sha, status, conclusion, title, summary)
        self._checks.setdefault(repo, []).append(run)
        return run

    def checks_for(self, repo: str, sha: str) -> list[CheckRun]:
        return [c for c in self._checks.get(repo, []) if c.sha == sha]

    def merge(self, repo: str, number: int) -> None:
        pull = self.pull(repo, number)
        base = self.files[repo][pull.base]
        base.update(self.files[repo][pull.head])
        self.shas[(repo, pull.base)] = pull.head_sha
        pull.merged = True


class RestGitHub:
    """Live client. Constructing it checks that the App id and key exist; calls happen later."""

    def __init__(
        self, settings: Settings, *, installation_id: int, client: httpx.Client | None = None
    ) -> None:
        self.app_id, self.private_key = settings.require_app()
        self.installation_id = installation_id
        self._client = client or httpx.Client(timeout=30.0)
        self._token: str | None = None

    def installation_token(self) -> str:
        if self._token:
            return self._token
        bearer = app_jwt(self.app_id, self.private_key)
        response = self._client.post(
            f"{API}/app/installations/{self.installation_id}/access_tokens",
            headers={
                "Authorization": f"Bearer {bearer}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
            },
        )
        if response.status_code >= 400:
            raise GitHubError(f"installation token failed: {response.status_code}")
        self._token = str(response.json()["token"])
        return self._token

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.installation_token()}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }

    def list_files(self, repo: str, ref: str) -> list[str]:
        response = self._client.get(
            f"{API}/repos/{repo}/git/trees/{ref}?recursive=1", headers=self._headers()
        )
        if response.status_code >= 400:
            raise GitHubError(f"tree {repo}@{ref}: {response.status_code}")
        return [item["path"] for item in response.json().get("tree", []) if item.get("type") == "blob"]

    def read_file(self, repo: str, ref: str, path: str) -> str | None:
        response = self._client.get(
            f"{API}/repos/{repo}/contents/{path}",
            params={"ref": ref},
            headers={**self._headers(), "Accept": "application/vnd.github.raw"},
        )
        if response.status_code == 404:
            return None
        if response.status_code >= 400:
            raise GitHubError(f"read {path}: {response.status_code}")
        return response.text

    def branch_from(self, repo: str, name: str, from_ref: str) -> None:
        base = self._client.get(f"{API}/repos/{repo}/git/ref/heads/{from_ref}", headers=self._headers())
        if base.status_code >= 400:
            raise GitHubError(f"ref {from_ref}: {base.status_code}")
        sha = base.json()["object"]["sha"]
        created = self._client.post(
            f"{API}/repos/{repo}/git/refs",
            headers=self._headers(),
            json={"ref": f"refs/heads/{name}", "sha": sha},
        )
        if created.status_code not in {201, 422}:
            raise GitHubError(f"branch {name}: {created.status_code}")

    def write_file(self, repo: str, ref: str, path: str, content: str, message: str) -> str:
        import base64

        current = self._client.get(
            f"{API}/repos/{repo}/contents/{path}", params={"ref": ref}, headers=self._headers()
        )
        body: dict[str, str] = {
            "message": message,
            "content": base64.b64encode(content.encode()).decode(),
            "branch": ref,
        }
        if current.status_code == 200:
            body["sha"] = current.json()["sha"]
        response = self._client.put(f"{API}/repos/{repo}/contents/{path}", headers=self._headers(), json=body)
        if response.status_code >= 400:
            raise GitHubError(f"write {path}: {response.status_code}")
        return str(response.json()["commit"]["sha"])

    def open_pull(self, repo: str, *, title: str, head: str, base: str, body: str) -> Pull:
        response = self._client.post(
            f"{API}/repos/{repo}/pulls",
            headers=self._headers(),
            json={"title": title, "head": head, "base": base, "body": body},
        )
        if response.status_code >= 400:
            raise GitHubError(f"open pull: {response.status_code} {response.text[:200]}")
        data = response.json()
        return Pull(
            number=int(data["number"]),
            title=title,
            body=body,
            head=head,
            base=base,
            head_sha=str(data["head"]["sha"]),
        )

    def pulls(self, repo: str) -> list[Pull]:
        response = self._client.get(
            f"{API}/repos/{repo}/pulls", params={"state": "open"}, headers=self._headers()
        )
        if response.status_code >= 400:
            raise GitHubError(f"list pulls: {response.status_code}")
        out = []
        for data in response.json():
            out.append(
                Pull(
                    number=int(data["number"]),
                    title=str(data["title"]),
                    body=str(data.get("body") or ""),
                    head=str(data["head"]["ref"]),
                    base=str(data["base"]["ref"]),
                    head_sha=str(data["head"]["sha"]),
                )
            )
        return out

    def pull(self, repo: str, number: int) -> Pull:
        response = self._client.get(f"{API}/repos/{repo}/pulls/{number}", headers=self._headers())
        if response.status_code >= 400:
            raise GitHubError(f"pull {number}: {response.status_code}")
        data = response.json()
        return Pull(
            number=number,
            title=str(data["title"]),
            body=str(data.get("body") or ""),
            head=str(data["head"]["ref"]),
            base=str(data["base"]["ref"]),
            head_sha=str(data["head"]["sha"]),
        )

    def upsert_comment(self, repo: str, pr: int, body: str, *, marker: str) -> Comment:
        listed = self._client.get(f"{API}/repos/{repo}/issues/{pr}/comments", headers=self._headers())
        if listed.status_code >= 400:
            raise GitHubError(f"list comments: {listed.status_code}")
        for item in listed.json():
            if marker in (item.get("body") or ""):
                updated = self._client.patch(
                    f"{API}/repos/{repo}/issues/comments/{item['id']}",
                    headers=self._headers(),
                    json={"body": body},
                )
                if updated.status_code >= 400:
                    raise GitHubError(f"update comment: {updated.status_code}")
                return Comment(id=int(item["id"]), body=body, pr=pr)
        created = self._client.post(
            f"{API}/repos/{repo}/issues/{pr}/comments", headers=self._headers(), json={"body": body}
        )
        if created.status_code >= 400:
            raise GitHubError(f"create comment: {created.status_code}")
        return Comment(id=int(created.json()["id"]), body=body, pr=pr)

    def open_issue(self, repo: str, *, title: str, body: str) -> int:
        response = self._client.post(
            f"{API}/repos/{repo}/issues", headers=self._headers(), json={"title": title, "body": body}
        )
        if response.status_code >= 400:
            raise GitHubError(f"open issue: {response.status_code}")
        return int(response.json()["number"])

    def upsert_check(
        self,
        repo: str,
        sha: str,
        *,
        status: str,
        conclusion: str | None,
        title: str,
        summary: str,
    ) -> CheckRun:
        existing = self._client.get(
            f"{API}/repos/{repo}/commits/{sha}/check-runs",
            params={"check_name": CHECK_NAME},
            headers=self._headers(),
        )
        body: dict[str, object] = {
            "name": CHECK_NAME,
            "head_sha": sha,
            "status": status,
            "output": {"title": title, "summary": summary[:65000]},
        }
        if conclusion:
            body["conclusion"] = conclusion
            body["status"] = "completed"
        if existing.status_code == 200 and existing.json().get("check_runs"):
            check_id = existing.json()["check_runs"][0]["id"]
            response = self._client.patch(
                f"{API}/repos/{repo}/check-runs/{check_id}", headers=self._headers(), json=body
            )
        else:
            response = self._client.post(f"{API}/repos/{repo}/check-runs", headers=self._headers(), json=body)
        if response.status_code >= 400:
            raise GitHubError(f"check run: {response.status_code} {response.text[:200]}")
        data = response.json()
        return CheckRun(
            id=int(data["id"]),
            name=CHECK_NAME,
            sha=sha,
            status=str(data.get("status") or status),
            conclusion=data.get("conclusion"),
            title=title,
            summary=summary,
        )

    def checks_for(self, repo: str, sha: str) -> list[CheckRun]:
        response = self._client.get(f"{API}/repos/{repo}/commits/{sha}/check-runs", headers=self._headers())
        if response.status_code >= 400:
            raise GitHubError(f"list checks: {response.status_code}")
        out = []
        for data in response.json().get("check_runs", []):
            output = data.get("output") or {}
            out.append(
                CheckRun(
                    id=int(data["id"]),
                    name=str(data["name"]),
                    sha=sha,
                    status=str(data["status"]),
                    conclusion=data.get("conclusion"),
                    title=str(output.get("title") or ""),
                    summary=str(output.get("summary") or ""),
                )
            )
        return out

    def merge(self, repo: str, number: int) -> None:
        response = self._client.put(
            f"{API}/repos/{repo}/pulls/{number}/merge",
            headers=self._headers(),
            json={"merge_method": "squash"},
        )
        if response.status_code >= 400:
            raise GitHubError(f"merge: {response.status_code}")


class SingleHub:
    """One client for tests and for a process that already has a repo in memory."""

    def __init__(self, github: GitHub) -> None:
        self.github = github

    def bind(self, installation_id: int | None) -> GitHub:
        del installation_id
        return self.github


class RestHub:
    """A fresh installation token per webhook. Requires the App id and private key."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def bind(self, installation_id: int | None) -> GitHub:
        if installation_id is None:
            raise NotConfigured("webhook payload had no installation id")
        return RestGitHub(self.settings, installation_id=installation_id)
