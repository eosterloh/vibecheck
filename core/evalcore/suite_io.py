"""Load, save and validate `.evals/suite.yaml`.

`${ENV}` placeholders are kept verbatim on disk; they are only resolved in memory by adapters
(see `interpolate_env`) so tokens never land in a committed file.

Credential-shaped names are not interpolated unless `EVALBOT_ALLOWED_ENV` lists them. A suite
`allowed_env` list can only narrow that set. `EVALBOT_ALLOWED_HOSTS` is a host ceiling the
suite cannot widen.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import yaml
from pydantic import ValidationError

from .models import Baseline, RunResult, Suite

ENV_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")
_HOST_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*://([^/?#]+)")
# Values that are credentials even when a pull request's suite.yaml asks for them.
SENSITIVE_ENV = frozenset(
    {
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "GEMINI_API_KEY",
        "GOOGLE_API_KEY",
        "OPENROUTER_API_KEY",
        "AWS_SECRET_ACCESS_KEY",
        "AWS_ACCESS_KEY_ID",
        "AWS_SESSION_TOKEN",
        "GITHUB_TOKEN",
        "GH_TOKEN",
        "HUGGING_FACE_HUB_TOKEN",
        "HF_TOKEN",
    }
)
_SECRET_VALUE = re.compile(
    r"(?i)(?:bearer|basic)\s+(?!\$\{)[A-Za-z0-9._\-+/=]{8,}"
    r"|sk-(?:ant-)?[A-Za-z0-9_\-]{8,}"
    r"|ghp_[A-Za-z0-9]{8,}"
    r"|github_pat_[A-Za-z0-9_]{8,}"
    r"|xox[baprs]-[A-Za-z0-9\-]{8,}"
    r"|AKIA[0-9A-Z]{16}"
    r"|AIza[0-9A-Za-z_\-]{20,}"
)
_REDACT_PATTERNS = (
    re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._\-]{8,}"),
    re.compile(r"(?i)\bbasic\s+[A-Za-z0-9+/=]{8,}"),
    re.compile(r"sk-(?:ant-)?[A-Za-z0-9_\-]{8,}"),
    re.compile(r"ghp_[A-Za-z0-9]{8,}"),
    re.compile(r"github_pat_[A-Za-z0-9_]{8,}"),
    re.compile(r"xox[baprs]-[A-Za-z0-9\-]{8,}"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"AIza[0-9A-Za-z_\-]{20,}"),
)
_SENSITIVE_KEYS = frozenset(
    {
        "authorization",
        "api_key",
        "apikey",
        "token",
        "access_token",
        "refresh_token",
        "password",
        "secret",
        "set-cookie",
        "cookie",
    }
)
_SECRET_NAME_SUFFIXES = ("_KEY", "_TOKEN", "_SECRET", "_PASSWORD", "_CREDENTIAL")
_AUTH_HEADERS = frozenset({"authorization", "x-api-key", "api-key", "x-auth-token", "proxy-authorization"})


class SuiteError(Exception):
    pass


class MissingEnvError(SuiteError):
    pass


class EnvNotAllowedError(SuiteError):
    """A template asked for an env var the allowlist does not permit."""


class HostNotAllowedError(SuiteError):
    """The resolved URL host is outside the allowed-hosts list."""


def referenced_env_names(value: str) -> list[str]:
    return [match.group(1) for match in ENV_RE.finditer(value)]


def _trusted_env_names() -> set[str] | None:
    raw = os.environ.get("EVALBOT_ALLOWED_ENV", "")
    if not raw.strip():
        return None
    return {part.strip() for part in raw.split(",") if part.strip()}


def effective_env_allowlist(declared: list[str]) -> frozenset[str] | None:
    """Names that may be interpolated.

    ``None`` means any non-credential name. A set is the only names allowed. Credential
    names are included only when ``EVALBOT_ALLOWED_ENV`` lists them; a suite cannot add them.
    """
    trusted = _trusted_env_names()
    declared_set = {name.strip() for name in declared if name.strip()}
    if trusted is None and not declared_set:
        return None
    if trusted is None:
        return frozenset(declared_set - SENSITIVE_ENV)
    if not declared_set:
        return frozenset(trusted)
    return frozenset(trusted & declared_set)


def interpolate_env(
    value: str,
    env: Mapping[str, str] | None = None,
    *,
    allowed: frozenset[str] | set[str] | None = None,
) -> str:
    env = os.environ if env is None else env
    trusted = _trusted_env_names() or set()
    missing: list[str] = []
    blocked: list[str] = []

    def sub(match: re.Match[str]) -> str:
        name, default = match.group(1), match.group(2)
        if name in SENSITIVE_ENV and name not in trusted:
            blocked.append(name)
            return ""
        if allowed is not None and name not in allowed:
            blocked.append(name)
            return ""
        if name in env:
            return env[name]
        if default is not None:
            return default
        missing.append(name)
        return ""

    out = ENV_RE.sub(sub, value)
    if blocked:
        names = ", ".join(sorted(set(blocked)))
        raise EnvNotAllowedError(
            f"environment variable(s) not on the allowlist: {names}. "
            "Declare target.allowed_env, and list credential names in EVALBOT_ALLOWED_ENV."
        )
    if missing:
        raise MissingEnvError(f"missing environment variable(s): {', '.join(sorted(set(missing)))}")
    return out


def literal_url_host(url: str) -> str | None:
    """Hostname when the URL's host contains no ``${...}`` placeholder."""
    match = _HOST_RE.match(url.strip())
    if match is None:
        return None
    hostport = match.group(1)
    if "${" in hostport:
        return None
    if "@" in hostport:
        hostport = hostport.rsplit("@", 1)[1]
    if hostport.startswith("["):
        end = hostport.find("]")
        if end == -1:
            return None
        return hostport[1:end].lower() or None
    host = hostport.split(":")[0].lower()
    return host or None


def _trusted_hosts() -> set[str] | None:
    raw = os.environ.get("EVALBOT_ALLOWED_HOSTS", "")
    if not raw.strip():
        return None
    return {part.strip().lower() for part in raw.split(",") if part.strip()}


def enforce_allowed_host(resolved_url: str, *, declared: list[str]) -> None:
    """Refuse to call a host outside the trusted ceiling and the suite's declared hosts."""
    trusted = _trusted_hosts()
    declared_set = {host.strip().lower() for host in declared if host.strip()}
    if trusted is None and not declared_set:
        return
    if trusted is not None and declared_set:
        allowed = trusted & declared_set
    elif trusted is not None:
        allowed = trusted
    else:
        allowed = declared_set
    host = (urlparse(resolved_url).hostname or "").lower()
    if not host or host not in allowed:
        shown = ", ".join(sorted(allowed)) or "(none)"
        raise HostNotAllowedError(f"refusing to call host {host or '(missing)'!r}; allowed hosts: {shown}")


def resolve_outbound(
    url: str,
    headers: Mapping[str, str],
    *,
    allowed_env: list[str],
    allowed_hosts: list[str],
    env: Mapping[str, str] | None = None,
) -> tuple[str, dict[str, str]]:
    allow = effective_env_allowlist(allowed_env)
    resolved_url = interpolate_env(url, env, allowed=allow)
    resolved_headers = {key: interpolate_env(value, env, allowed=allow) for key, value in headers.items()}
    enforce_allowed_host(resolved_url, declared=allowed_hosts)
    return resolved_url, resolved_headers


def literal_secret_findings(headers: Mapping[str, str]) -> list[str]:
    """Header values that look like secrets written into the suite instead of ``${ENV}``."""
    findings: list[str] = []
    for name, value in headers.items():
        if _SECRET_VALUE.search(value):
            findings.append(
                f"header {name!r} has a literal secret value; write ${{VAR}} and keep the value in the environment"
            )
            continue
        if name.lower() in _AUTH_HEADERS and "${" not in value and len(value.strip()) >= 12:
            findings.append(
                f"header {name!r} has a literal secret value; write ${{VAR}} and keep the value in the environment"
            )
    return findings


def _secret_values_from_env() -> list[str]:
    found: list[str] = []
    for name, value in os.environ.items():
        if not value or len(value) < 12:
            continue
        upper = name.upper()
        if upper in SENSITIVE_ENV or upper.endswith(_SECRET_NAME_SUFFIXES):
            found.append(value)
    found.sort(key=len, reverse=True)
    return found


def _redact_text(text: str, secrets: list[str]) -> str:
    for secret in secrets:
        if secret and secret in text:
            text = text.replace(secret, "[redacted]")
    for pattern in _REDACT_PATTERNS:
        text = pattern.sub("[redacted]", text)
    return text


def redact_tree(obj: Any, secrets: list[str] | None = None) -> Any:
    """Replace credential values and sensitive object keys before a run is written to disk."""
    secrets = _secret_values_from_env() if secrets is None else secrets
    if isinstance(obj, str):
        return _redact_text(obj, secrets)
    if isinstance(obj, list):
        return [redact_tree(item, secrets) for item in obj]
    if isinstance(obj, dict):
        redacted: dict[str, Any] = {}
        for key, value in obj.items():
            if str(key).lower() in _SENSITIVE_KEYS:
                redacted[str(key)] = "[redacted]"
            else:
                redacted[str(key)] = redact_tree(value, secrets)
        return redacted
    return obj


class _Dumper(yaml.SafeDumper):
    pass


def _str_presenter(dumper: yaml.SafeDumper, data: str) -> yaml.Node:
    if "\n" in data:
        return dumper.represent_scalar("tag:yaml.org,2002:str", data, style="|")
    return dumper.represent_scalar("tag:yaml.org,2002:str", data)


_Dumper.add_representer(str, _str_presenter)


def _flow_small(obj: Any) -> Any:
    return obj


def dump_yaml(data: Any) -> str:
    return yaml.dump(data, Dumper=_Dumper, sort_keys=False, allow_unicode=True, width=100)


def suite_to_dict(suite: Suite) -> dict[str, Any]:
    data = suite.model_dump(mode="json", by_alias=True, exclude_none=True)
    target_defaults = {
        name: f.get_default(call_default_factory=True)
        for name, f in type(suite.target).model_fields.items()
        if not f.is_required()
    }
    data["target"] = {
        k: v
        for k, v in data["target"].items()
        if k in ("kind", "url", "model", "input_messages", "answer_path", "body_template")
        or v != target_defaults.get(k)
    }
    for key in ("gate", "judge"):
        defaults = type(getattr(suite, key))().model_dump(mode="json")
        data[key] = {
            k: v
            for k, v in data[key].items()
            if v != defaults.get(k)
            or k in ("min_effect", "gated", "baseline_runs", "model", "samples", "prompts")
        }
    cases = []
    for c in data["cases"]:
        cases.append(
            {k: v for k, v in c.items() if v not in ([], {}, None) and not (k == "expect" and v == "answer")}
        )
    data["cases"] = cases
    if not data.get("graders"):
        data.pop("graders", None)
    return data


def load_suite(path: str | Path) -> Suite:
    p = Path(path)
    if not p.exists():
        raise SuiteError(f"suite not found: {p}")
    try:
        raw = yaml.safe_load(p.read_text())
    except yaml.YAMLError as e:
        raise SuiteError(f"{p}: invalid YAML: {e}") from e
    if not isinstance(raw, dict):
        raise SuiteError(f"{p}: expected a mapping at the top level")
    try:
        return Suite.model_validate(raw)
    except ValidationError as e:
        raise SuiteError(f"{p}: {_format_errors(e)}") from e


def save_suite(suite: Suite, path: str | Path) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    header = "# Generated by evalbot. Review the cases, then commit this file.\n"
    p.write_text(header + dump_yaml(suite_to_dict(suite)))
    return p


def validate_file(path: str | Path) -> tuple[Suite | None, list[str]]:
    try:
        suite = load_suite(path)
    except SuiteError as e:
        return None, [str(e)]
    warnings: list[str] = []
    if len(suite.cases) < 10:
        warnings.append(f"only {len(suite.cases)} cases; the gate needs ~30+ for tight confidence intervals")
    refs = sum(1 for c in suite.cases if c.reference)
    if "correctness" in suite.metrics and refs == 0:
        warnings.append("metric 'correctness' is enabled but no case has a reference answer")
    if "refusal" in suite.metrics and not any(c.expect == "refuse" for c in suite.cases):
        warnings.append(
            "metric 'refusal' is enabled but no case expects a refusal (only false refusals will be scored)"
        )
    for g in suite.gate.gated:
        if g not in suite.effective_metrics():
            warnings.append(f"gate.gated lists '{g}' which is not in metrics")
    if suite.target.kind == "http":
        target = suite.target
        warnings.extend(literal_secret_findings(target.headers))
        declared = set(target.allowed_env)
        names: list[str] = []
        for field in (target.url, *target.headers.values()):
            for match in ENV_RE.finditer(field):
                name = match.group(1)
                names.append(name)
                if name not in os.environ and match.group(2) is None:
                    warnings.append(f"${{{name}}} is not set in this environment")
                if name in SENSITIVE_ENV and name not in (_trusted_env_names() or set()):
                    warnings.append(
                        f"${{{name}}} is a credential; it is not sent unless EVALBOT_ALLOWED_ENV lists it"
                    )
                elif declared and name not in declared:
                    warnings.append(f"${{{name}}} is not declared in target.allowed_env")
        if names and not declared:
            warnings.append(
                "env placeholders are not declared in target.allowed_env (credential names are still blocked)"
            )
        if (
            any("${" in value for value in target.headers.values())
            and not target.allowed_hosts
            and _trusted_hosts() is None
        ):
            warnings.append(
                "headers interpolate env vars and target.allowed_hosts is empty; "
                "set allowed_hosts or EVALBOT_ALLOWED_HOSTS so a pull request cannot retarget them"
            )
    return suite, warnings


def _format_errors(e: ValidationError) -> str:
    lines = []
    for err in e.errors():
        loc = ".".join(str(x) for x in err["loc"])
        lines.append(f"{loc}: {err['msg']}")
    return "; ".join(lines)


def suite_json_schema() -> dict[str, Any]:
    schema = Suite.model_json_schema(by_alias=True)
    schema["$schema"] = "https://json-schema.org/draft/2020-12/schema"
    schema["title"] = "evalcore suite (.evals/suite.yaml)"
    return schema


def suite_hash(suite: Suite) -> str:
    """Identity of what is measured (cases, metrics, judge) — not where (target URL changes per PR)."""
    payload = {
        "cases": [c.model_dump(mode="json", by_alias=True) for c in suite.cases],
        "metrics": suite.effective_metrics(),
        "judge": suite.judge.model_dump(mode="json"),
        "graders": [g.model_dump(mode="json") for g in suite.graders],
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()[:16]


def write_json(obj: RunResult | Baseline | Any, path: str | Path) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    if hasattr(obj, "model_dump"):
        data = redact_tree(obj.model_dump(mode="json", by_alias=True))
        p.write_text(json.dumps(data, indent=2))
    else:
        p.write_text(json.dumps(redact_tree(obj), indent=2, default=str))
    return p


def load_run(path: str | Path) -> RunResult:
    return RunResult.model_validate_json(Path(path).read_text())


def load_runs_or_baseline(paths: list[str | Path]) -> list[RunResult]:
    runs: list[RunResult] = []
    for path in paths:
        data = json.loads(Path(path).read_text())
        if "runs" in data:
            runs.extend(Baseline.model_validate(data).runs)
        else:
            runs.append(RunResult.model_validate(data))
    return runs
