"""Import OpenAI Evals (the product shuts down 30 Nov) into an evalcore suite.

Bundle shape::

    {"eval": <eval object>, "items": [...], "runs": [{..., "output_items": [...]}]}

A bare eval object, or a JSON list of bundles, is accepted by :func:`import_file`.
The API key is held on :class:`OpenAIClient` and is never written to a suite, report,
or exception message.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, Literal

import httpx
from jinja2 import ChainableUndefined
from jinja2.sandbox import SandboxedEnvironment

from evalcore.importers.formula import ident, reject_reason, rename
from evalcore.models import Assertion, Case, GateConfig, GraderSpec, Message, ModelPromptTarget, Suite
from evalcore.suite_io import save_suite

_OUTPUT_TEXT = "{{ sample.output_text }}"
_INPUT_KEYS = ("input", "question", "prompt", "query", "text")
_REFERENCE_KEYS = ("ideal", "answer", "expected", "reference", "target", "label")
_ROUGE_N = {f"rouge_{i}" for i in range(1, 6)}
_BLEU_ALIASES = {"gleu", "meteor"}
_EVAL_KEYS = {"id", "object", "name", "data_source_config", "testing_criteria", "metadata", "created_at"}
_RUN_EXTRA_KEYS = ("error", "report_url", "per_model_usage", "metadata")
_DS_KEYS = {"type", "model", "input_messages", "sampling_params", "source"}
_JINJA = SandboxedEnvironment(undefined=ChainableUndefined, autoescape=False)
_SLUG_RE = re.compile(r"[^a-z0-9]+")
_PLACEHOLDER_MODEL = "gpt-4o-mini"

SimMetric = Literal["fuzzy_match", "bleu", "rouge_l", "cosine"]
AssertKind = Literal["equals", "not_equals", "contains", "contains_ci", "similarity", "python"]
MsgRole = Literal["system", "developer", "user", "assistant"]


@dataclass
class ImportResult:
    suite: Suite
    report_md: str
    mapped: list[str]
    approximated: list[tuple[str, str]]
    unmapped: list[tuple[str, str]]


class OpenAIAPIError(RuntimeError):
    """Raised when the Evals API fails. The message never contains the API key."""


class OpenAIClient:
    """Minimal async client for ``GET /v1/evals`` and the run / output-item lists.

    ``api_key`` is sent as a bearer token and kept in memory only.
    """

    def __init__(
        self,
        api_key: str,
        *,
        base_url: str = "https://api.openai.com/v1",
        http: httpx.AsyncClient | None = None,
    ) -> None:
        self._api_key = api_key
        self._owns_http = http is None
        self._http = (
            http if http is not None else httpx.AsyncClient(base_url=base_url.rstrip("/"), timeout=60.0)
        )
        self._headers = {"Authorization": f"Bearer {api_key}"}

    def __repr__(self) -> str:
        return "OpenAIClient(base_url=...)"

    async def aclose(self) -> None:
        if self._owns_http:
            await self._http.aclose()
            self._owns_http = False

    async def list_evals(self) -> list[dict[str, Any]]:
        return await self._paginate("evals")

    async def get_eval(self, eval_id: str) -> dict[str, Any]:
        return await self._get(f"evals/{eval_id}")

    async def list_runs(self, eval_id: str) -> list[dict[str, Any]]:
        return await self._paginate(f"evals/{eval_id}/runs")

    async def list_output_items(self, eval_id: str, run_id: str) -> list[dict[str, Any]]:
        return await self._paginate(f"evals/{eval_id}/runs/{run_id}/output_items")

    async def _paginate(self, path: str) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        after: str | None = None
        seen: set[str] = set()
        for _ in range(1000):
            params: dict[str, str] = {"limit": "100"}
            if after:
                params["after"] = after
            body = await self._get(path, params)
            data = body.get("data")
            if not isinstance(data, list):
                break
            for entry in data:
                if isinstance(entry, dict):
                    items.append(entry)
            if not body.get("has_more"):
                break
            cursor = body.get("last_id")
            if not isinstance(cursor, str) or not cursor:
                last = data[-1] if data else None
                cursor = last.get("id") if isinstance(last, dict) else None
            if not isinstance(cursor, str) or not cursor or cursor in seen:
                break
            seen.add(cursor)
            after = cursor
        return items

    async def _get(self, path: str, params: dict[str, str] | None = None) -> dict[str, Any]:
        try:
            response = await self._http.get(path, params=params, headers=self._headers)
        except httpx.HTTPError as exc:
            raise OpenAIAPIError(f"OpenAI API request failed for {path}: {exc.__class__.__name__}") from None
        if response.status_code >= 400:
            detail = _redact(response.text[:500], self._api_key)
            raise OpenAIAPIError(
                _redact(f"OpenAI API {response.status_code} for {path}: {detail}", self._api_key)
            )
        try:
            body = response.json()
        except ValueError:
            raise OpenAIAPIError(f"OpenAI API returned non-JSON for {path}") from None
        if not isinstance(body, dict):
            raise OpenAIAPIError(f"OpenAI API returned unexpected JSON for {path}")
        return body


async def fetch_bundle(client: OpenAIClient, eval_id: str, *, include_runs: bool) -> dict[str, Any]:
    """Download one eval. Runs and their output items are included only when requested.

    The prompt template lives on the run, so ``include_runs=False`` yields a grader-only
    bundle and the importer falls back to a placeholder target.
    """
    ev = await client.get_eval(eval_id)
    bundle: dict[str, Any] = {"eval": ev}
    if not include_runs:
        return bundle
    runs = await client.list_runs(eval_id)
    bundled: list[dict[str, Any]] = []
    for run in runs:
        copied = dict(run)
        run_id = copied.get("id")
        if isinstance(run_id, str) and run_id:
            copied["output_items"] = await client.list_output_items(eval_id, run_id)
        else:
            copied["output_items"] = []
        bundled.append(copied)
    bundle["runs"] = bundled
    return bundle


async def import_live(
    api_key: str,
    *,
    eval_ids: list[str] | None = None,
    all_evals: bool = False,
    include_runs: bool = True,
    allow_python: bool = False,
    base_url: str = "https://api.openai.com/v1",
    today: date | None = None,
) -> list[ImportResult]:
    """Fetch evals and import them. ``all_evals`` lists the account; otherwise ``eval_ids``."""
    client = OpenAIClient(api_key, base_url=base_url)
    try:
        if all_evals:
            found = await client.list_evals()
            ids = [str(ev["id"]) for ev in found if ev.get("id")]
        else:
            ids = list(eval_ids or [])
        results: list[ImportResult] = []
        for eval_id in ids:
            bundle = await fetch_bundle(client, eval_id, include_runs=include_runs)
            results.append(
                import_bundle(bundle, allow_python=allow_python, include_runs=include_runs, today=today)
            )
        return results
    finally:
        await client.aclose()


def import_file(
    path: str | Path,
    *,
    allow_python: bool = False,
    include_runs: bool = True,
    today: date | None = None,
) -> list[ImportResult]:
    raw = json.loads(Path(path).read_text())
    return [
        import_bundle(bundle, allow_python=allow_python, include_runs=include_runs, today=today)
        for bundle in _coerce_bundles(raw)
    ]


def import_bundle(
    bundle: dict[str, Any],
    *,
    allow_python: bool = False,
    include_runs: bool = True,
    today: date | None = None,
) -> ImportResult:
    wrapped = _as_bundle(bundle)
    raw_eval = wrapped.get("eval")
    ev: dict[str, Any] = raw_eval if isinstance(raw_eval, dict) else {}
    imported_on = (today or date.today()).isoformat()
    raw_id = ev.get("id")
    eval_id = raw_id if isinstance(raw_id, str) else ""
    raw_name = ev.get("name")
    eval_name = raw_name if isinstance(raw_name, str) and raw_name.strip() else (eval_id or "imported eval")
    suite_name = _slug(eval_name, "eval")
    runs = _dict_list(wrapped.get("runs"))
    items = _collect_items(wrapped, runs)
    acc = _Acc(allow_python=allow_python)
    _note_eval_extras(ev, acc)
    prompt = _pick_prompt(runs, acc)
    _note_run_extras(runs, acc, prompt)
    criteria = ev.get("testing_criteria")
    if isinstance(criteria, list):
        _map_criteria(criteria, acc)
    elif criteria is not None:
        acc.flagged.append("testing_criteria is not a list; no graders were imported")
        acc.raw_unmapped.append({"testing_criteria": criteria})
    cases = _build_cases(items, suite_name, prompt, acc)
    if not cases and acc.assertions:
        acc.preserved["unattached_assertions"] = [
            {
                "name": tpl.name,
                "type": tpl.kind,
                "source": tpl.source,
                "reference": tpl.reference_template,
                "threshold": tpl.threshold,
                "metric": tpl.metric,
            }
            for tpl in acc.assertions
        ]
        acc.flagged.append("assertions were not attached because the bundle has no items; kept in x-openai")
    if include_runs:
        attached = _attach_recordings(cases, items, runs)
        if runs and attached == 0 and not any(_is_completed(run) for run in runs):
            acc.flagged.append("no completed run; recorded outputs were not attached")
    elif runs:
        acc.flagged.append("recorded outputs were not attached because include_runs is false")
    metrics = (["assertions"] if acc.assertions else []) + list(acc.metric_names)
    x_openai = _x_openai(ev, eval_id, acc)
    suite = Suite(
        name=suite_name,
        target=_target(prompt),
        metrics=metrics,
        gate=GateConfig(gated=list(metrics)),
        graders=list(acc.graders),
        cases=cases,
        meta={"imported_from": "openai", "eval_id": eval_id, "imported": imported_on},
        x_openai=x_openai,
    )
    mapped = [row.name for row in acc.rows if row.status == "mapped"]
    approximated = [(row.name, row.notes) for row in acc.rows if row.status == "approximated"]
    unmapped = [(row.name, row.notes) for row in acc.rows if row.status == "unmapped"]
    report = _report(
        eval_name=eval_name,
        eval_id=eval_id,
        suite_name=suite_name,
        imported_on=imported_on,
        prompt=prompt,
        rows=acc.rows,
        flagged=_dedupe(acc.flagged),
        runs=runs,
    )
    return ImportResult(
        suite=suite,
        report_md=report,
        mapped=mapped,
        approximated=approximated,
        unmapped=unmapped,
    )


def write_outputs(result: ImportResult, out: str | Path) -> tuple[Path, Path]:
    suite_path = save_suite(result.suite, out)
    report_path = suite_path.parent / "MIGRATION_REPORT.md"
    report_path.write_text(result.report_md)
    return suite_path, report_path


# ---------------------------------------------------------------- internals


@dataclass
class _Row:
    name: str
    openai_type: str
    maps_to: str
    status: str
    notes: str


@dataclass
class _AssertTpl:
    kind: AssertKind
    name: str
    reference_template: str | None = None
    metric: SimMetric = "fuzzy_match"
    threshold: float | None = None
    source: str | None = None


@dataclass
class _Sampling:
    temperature: float | None = None
    max_tokens: int | None = None
    top_p: float | None = None
    seed: int | None = None
    alias_note: str | None = None


@dataclass
class _Prompt:
    messages: list[Message]
    model: str
    temperature: float | None = None
    max_tokens: int | None = None
    top_p: float | None = None
    seed: int | None = None
    placeholder: bool = False
    run_label: str | None = None
    run_id: str | None = None


@dataclass
class _Acc:
    allow_python: bool
    rows: list[_Row] = field(default_factory=list)
    assertions: list[_AssertTpl] = field(default_factory=list)
    graders: list[GraderSpec] = field(default_factory=list)
    metric_names: list[str] = field(default_factory=list)
    raw_unmapped: list[Any] = field(default_factory=list)
    flagged: list[str] = field(default_factory=list)
    preserved: dict[str, Any] = field(default_factory=dict)
    reference_template: str | None = None
    used: set[str] = field(default_factory=set)


def _coerce_bundles(data: Any) -> list[dict[str, Any]]:
    if isinstance(data, list):
        bundles: list[dict[str, Any]] = []
        for index, entry in enumerate(data):
            if not isinstance(entry, dict):
                raise ValueError(f"bundle list item {index} is not an object")
            bundles.extend(_coerce_bundles(entry))
        return bundles
    if isinstance(data, dict):
        return [_as_bundle(data)]
    raise ValueError("expected a JSON object or list of OpenAI eval bundles")


def _as_bundle(data: dict[str, Any]) -> dict[str, Any]:
    if isinstance(data.get("eval"), dict):
        return data
    if data.get("object") == "eval" or "testing_criteria" in data or "data_source_config" in data:
        ev = {key: value for key, value in data.items() if key not in {"items", "runs"}}
        bundle: dict[str, Any] = {"eval": ev}
        if "items" in data:
            bundle["items"] = data["items"]
        if "runs" in data:
            bundle["runs"] = data["runs"]
        return bundle
    raise ValueError("not an OpenAI eval bundle")


def _dict_list(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    return [entry for entry in value if isinstance(entry, dict)]


def _collect_items(bundle: dict[str, Any], runs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    top = bundle.get("items")
    if isinstance(top, list) and top:
        return [_as_item(entry) for entry in top]
    if runs:
        from_first = _items_from_source(runs[0])
        if from_first:
            return from_first
    for run in runs:
        found: list[dict[str, Any]] = []
        for output in _dict_list(run.get("output_items")):
            item = output.get("datasource_item")
            if isinstance(item, dict):
                found.append(dict(item))
        if found:
            return found
    return []


def _items_from_source(run: dict[str, Any]) -> list[dict[str, Any]]:
    data_source = run.get("data_source")
    if not isinstance(data_source, dict):
        return []
    source = data_source.get("source")
    if not isinstance(source, dict):
        return []
    content = source.get("content")
    if not isinstance(content, list):
        return []
    items: list[dict[str, Any]] = []
    for entry in content:
        if not isinstance(entry, dict):
            continue
        item = entry.get("item")
        if isinstance(item, dict):
            items.append(dict(item))
    return items


def _as_item(entry: Any) -> dict[str, Any]:
    if isinstance(entry, dict):
        return dict(entry)
    return {"text": _stringify(entry)}


def _note_eval_extras(ev: dict[str, Any], acc: _Acc) -> None:
    extras = {key: value for key, value in ev.items() if key not in _EVAL_KEYS}
    if extras:
        acc.preserved["eval_extras"] = extras
        acc.flagged.append("eval fields with no suite home were kept in x-openai.preserved.eval_extras")
    if "data_source_config" not in ev:
        acc.flagged.append("eval.data_source_config is missing")


def _note_run_extras(runs: list[dict[str, Any]], acc: _Acc, prompt: _Prompt) -> None:
    file_ids: list[dict[str, Any]] = []
    run_extras: dict[str, Any] = {}
    sampling: dict[str, Any] = {}
    other_runs: dict[str, Any] = {}
    for run in runs:
        label = _run_label(run)
        raw_ds = run.get("data_source")
        data_source: dict[str, Any] = raw_ds if isinstance(raw_ds, dict) else {}
        raw_source = data_source.get("source")
        source: dict[str, Any] = raw_source if isinstance(raw_source, dict) else {}
        if source.get("type") == "file_id":
            file_ids.append({"run": label, "file_id": source.get("id")})
        extra = {key: run[key] for key in _RUN_EXTRA_KEYS if run.get(key) not in (None, {}, [], "")}
        ds_extra = {key: value for key, value in data_source.items() if key not in _DS_KEYS}
        if ds_extra:
            extra["data_source"] = ds_extra
        if extra:
            run_extras[label] = extra
        chosen = _is_chosen_run(run, prompt)
        params = data_source.get("sampling_params")
        if isinstance(params, dict):
            if chosen:
                _sampling, leftover = _split_sampling(params)
            else:
                leftover = dict(params)
            if leftover:
                sampling[label] = leftover
        if not chosen and data_source:
            other: dict[str, Any] = {}
            if data_source.get("model"):
                other["model"] = data_source.get("model")
            if data_source.get("input_messages"):
                other["input_messages"] = data_source.get("input_messages")
            if other:
                other_runs[label] = other
    if file_ids:
        acc.preserved["file_ids"] = file_ids
        acc.flagged.append("run data_source.source type file_id was not inlined; file id kept in x-openai")
    if run_extras:
        acc.preserved["run_extras"] = run_extras
        acc.flagged.append("run fields with no suite home were kept in x-openai.preserved.run_extras")
    if sampling:
        acc.preserved["sampling_params"] = sampling
        acc.flagged.append("sampling_params that do not fit model_prompt were kept in x-openai")
    if other_runs:
        acc.preserved["other_runs"] = other_runs
        acc.flagged.append("prompts from runs that were not selected as the target were kept in x-openai")


def _pick_prompt(runs: list[dict[str, Any]], acc: _Acc) -> _Prompt:
    ranked = _recent(runs)
    template_run: dict[str, Any] | None = None
    reference_run: dict[str, Any] | None = None
    for run in ranked:
        kind = _input_kind(run)
        if kind == "template" and template_run is None:
            template_run = run
        elif kind == "item_reference" and reference_run is None:
            reference_run = run
    chosen = template_run or reference_run
    if chosen is None:
        return _Prompt(
            messages=[Message(role="user", content="{{ input }}")],
            model=_PLACEHOLDER_MODEL,
            placeholder=True,
        )
    data_source = chosen["data_source"]
    model = data_source.get("model") if isinstance(data_source.get("model"), str) else None
    if not model:
        model = chosen.get("model") if isinstance(chosen.get("model"), str) else None
    if not model:
        model = _PLACEHOLDER_MODEL
        acc.flagged.append(f"run `{_run_label(chosen)}` has no model; using {_PLACEHOLDER_MODEL}")
    sampling, _leftover = _split_sampling(
        data_source.get("sampling_params") if isinstance(data_source.get("sampling_params"), dict) else {}
    )
    if sampling.alias_note:
        acc.flagged.append(sampling.alias_note)
    messages, notes = _prompt_messages(data_source.get("input_messages"))
    acc.flagged.extend(notes)
    return _Prompt(
        messages=messages,
        model=model,
        temperature=sampling.temperature,
        max_tokens=sampling.max_tokens,
        top_p=sampling.top_p,
        seed=sampling.seed,
        placeholder=False,
        run_label=_run_label(chosen),
        run_id=chosen.get("id") if isinstance(chosen.get("id"), str) else None,
    )


def _is_chosen_run(run: Mapping[str, Any], prompt: _Prompt) -> bool:
    if prompt.placeholder:
        return False
    if prompt.run_id and run.get("id") == prompt.run_id:
        return True
    return bool(prompt.run_id is None and _run_label(run) == prompt.run_label)


def _input_kind(run: dict[str, Any]) -> str | None:
    data_source = run.get("data_source")
    if not isinstance(data_source, dict) or data_source.get("type") not in {"completions", "responses"}:
        return None
    messages = data_source.get("input_messages")
    if not isinstance(messages, dict):
        return None
    kind = messages.get("type")
    if kind == "template" and isinstance(messages.get("template"), list):
        return "template"
    if kind == "item_reference":
        return "item_reference"
    return None


def _prompt_messages(raw: Any) -> tuple[list[Message], list[str]]:
    if not isinstance(raw, dict):
        return [Message(role="user", content="{{ input }}")], [
            "input_messages was missing; used a placeholder user message"
        ]
    if raw.get("type") == "item_reference":
        ref = raw.get("item_reference")
        text = ref.strip() if isinstance(ref, str) and ref.strip() else "item.input"
        content = text if text.startswith("{{") else "{{ " + text + " }}"
        return [Message(role="user", content=content)], []
    template = raw.get("template")
    messages, notes = _as_messages(template)
    if not messages:
        return [Message(role="user", content="{{ input }}")], notes or ["input_messages template was empty"]
    return messages, notes


def _split_sampling(params: Mapping[str, Any]) -> tuple[_Sampling, dict[str, Any]]:
    leftover: dict[str, Any] = dict(params)
    sampling = _Sampling()
    if "temperature" in params:
        value = _as_float(params.get("temperature"))
        if value is not None:
            sampling.temperature = value
            leftover.pop("temperature", None)
    if "top_p" in params:
        value = _as_float(params.get("top_p"))
        if value is not None:
            sampling.top_p = value
            leftover.pop("top_p", None)
    if "seed" in params:
        value = _as_int(params.get("seed"))
        if value is not None:
            sampling.seed = value
            leftover.pop("seed", None)
    if "max_completion_tokens" in params:
        value = _as_int(params.get("max_completion_tokens"))
        if value is not None:
            sampling.max_tokens = value
            leftover.pop("max_completion_tokens", None)
    elif "max_completions_tokens" in params:
        value = _as_int(params.get("max_completions_tokens"))
        if value is not None:
            sampling.max_tokens = value
            leftover.pop("max_completions_tokens", None)
            sampling.alias_note = "max_completions_tokens accepted as max_completion_tokens"
    return sampling, leftover


def _map_criteria(criteria: list[Any], acc: _Acc) -> None:
    for index, grader in enumerate(criteria):
        base = _grader_base_name(grader, index)
        if base == "assertions":
            base = "assertions_grader"
            acc.flagged.append("grader name 'assertions' was renamed to assertions_grader")
        stored = _unique_exact(base, acc.used)
        _map_one(grader, acc, display=stored, stored=stored, top_level=True)


def _grader_base_name(grader: Any, index: int) -> str:
    if isinstance(grader, dict):
        name = grader.get("name")
        if isinstance(name, str) and name.strip():
            return name.strip()
        gtype = grader.get("type")
        if isinstance(gtype, str) and gtype.strip():
            return f"{gtype.strip()}-{index}"
    return f"grader-{index}"


def _map_one(grader: Any, acc: _Acc, *, display: str, stored: str, top_level: bool) -> bool:
    if not isinstance(grader, dict):
        _unmapped(acc, display, "invalid", "grader is not an object", {"value": grader})
        return False
    gtype = grader.get("type")
    if gtype == "string_check":
        return _map_string(grader, acc, display=display, stored=stored)
    if gtype == "text_similarity":
        return _map_similarity(grader, acc, display=display, stored=stored)
    if gtype == "label_model":
        return _map_label(grader, acc, display=display, stored=stored, top_level=top_level)
    if gtype == "score_model":
        return _map_score(grader, acc, display=display, stored=stored, top_level=top_level)
    if gtype == "python":
        return _map_python(grader, acc, display=display, stored=stored)
    if gtype == "multi":
        return _map_multi(grader, acc, display=display, stored=stored, top_level=top_level)
    label = gtype if isinstance(gtype, str) and gtype else "unknown"
    _unmapped(acc, display, label, f"unsupported grader type '{label}'", grader)
    return False


def _map_string(grader: dict[str, Any], acc: _Acc, *, display: str, stored: str) -> bool:
    operation = grader.get("operation")
    op = operation.strip().lower() if isinstance(operation, str) else ""
    kind = _string_kind(op)
    if kind is None:
        _unmapped(acc, display, "string_check", f"unsupported string_check operation '{operation}'", grader)
        return False
    reference = _tmpl(grader.get("reference"))
    notes: list[str] = []
    status = "mapped"
    if op == "neq":
        notes.append("operation neq treated as ne")
    sample_input = _tmpl(grader.get("input"))
    if not _is_output_text(sample_input):
        status = "approximated"
        notes.append(
            f"grader input is {sample_input!r}, not `{_OUTPUT_TEXT}`; compared against the full answer text"
        )
    _keep_extras(acc, display, grader, {"type", "name", "input", "reference", "operation"})
    acc.assertions.append(_AssertTpl(kind=kind, name=stored, reference_template=reference))
    if acc.reference_template is None:
        acc.reference_template = reference
    _row(acc, display, "string_check", f"assert.{kind} `{stored}`", status, notes)
    return True


def _map_similarity(grader: dict[str, Any], acc: _Acc, *, display: str, stored: str) -> bool:
    metric_name = grader.get("evaluation_metric")
    metric_key = metric_name.strip().lower() if isinstance(metric_name, str) else ""
    metric, metric_note = _similarity_metric(metric_key)
    if metric is None:
        _unmapped(
            acc,
            display,
            "text_similarity",
            metric_note or f"unsupported evaluation_metric '{metric_name}'",
            grader,
        )
        return False
    reference = _tmpl(grader.get("reference"))
    notes: list[str] = []
    status = "mapped"
    if metric_note:
        status = "approximated"
        notes.append(metric_note)
    sample_input = _tmpl(grader.get("input"))
    if not _is_output_text(sample_input):
        status = "approximated"
        notes.append(
            f"grader input is {sample_input!r}, not `{_OUTPUT_TEXT}`; compared against the full answer text"
        )
    threshold = _threshold(grader, notes)
    _keep_extras(
        acc,
        display,
        grader,
        {"type", "name", "input", "reference", "evaluation_metric", "pass_threshold"},
    )
    acc.assertions.append(
        _AssertTpl(
            kind="similarity",
            name=stored,
            reference_template=reference,
            metric=metric,
            threshold=threshold,
        )
    )
    if acc.reference_template is None:
        acc.reference_template = reference
    _row(acc, display, "text_similarity", f"assert.similarity {metric} `{stored}`", status, notes)
    return True


def _map_label(
    grader: dict[str, Any],
    acc: _Acc,
    *,
    display: str,
    stored: str,
    top_level: bool,
) -> bool:
    messages, notes = _as_messages(grader.get("input"))
    model, model_notes = _grader_model(grader)
    notes.extend(model_notes)
    labels = _str_list(grader.get("labels"))
    passing = _str_list(grader.get("passing_labels"))
    status = "approximated" if notes else "mapped"
    _keep_extras(acc, display, grader, {"type", "name", "input", "model", "labels", "passing_labels"})
    acc.graders.append(
        GraderSpec(
            name=stored,
            type="label_model",
            model=model,
            input=messages,
            labels=labels,
            passing_labels=passing,
        )
    )
    if top_level:
        acc.metric_names.append(stored)
    _row(acc, display, "label_model", f"grader.{stored}", status, notes)
    return True


def _map_score(
    grader: dict[str, Any],
    acc: _Acc,
    *,
    display: str,
    stored: str,
    top_level: bool,
) -> bool:
    messages, notes = _as_messages(grader.get("input"))
    model, model_notes = _grader_model(grader)
    notes.extend(model_notes)
    range_tuple, range_note = _score_range(grader)
    if range_note:
        notes.append(range_note)
    threshold = _threshold(grader, notes)
    if isinstance(grader.get("sampling_params"), dict):
        bucket = acc.preserved.setdefault("grader_sampling_params", {})
        if isinstance(bucket, dict):
            bucket[display] = grader["sampling_params"]
        acc.flagged.append(f"`{display}` sampling_params has no grader field; kept in x-openai")
    status = "approximated" if notes else "mapped"
    _keep_extras(
        acc,
        display,
        grader,
        {"type", "name", "input", "model", "range", "pass_threshold", "sampling_params"},
    )
    acc.graders.append(
        GraderSpec(
            name=stored,
            type="score_model",
            model=model,
            input=messages,
            range=range_tuple,
            pass_threshold=threshold,
        )
    )
    if top_level:
        acc.metric_names.append(stored)
    _row(acc, display, "score_model", f"grader.{stored}", status, notes)
    return True


def _map_python(grader: dict[str, Any], acc: _Acc, *, display: str, stored: str) -> bool:
    if not acc.allow_python:
        _unmapped(
            acc,
            display,
            "python",
            "python grader requires --allow-python (runs sandboxed, no network)",
            grader,
        )
        return False
    source = grader.get("source") if isinstance(grader.get("source"), str) else ""
    notes: list[str] = []
    if not source:
        notes.append("python grader has an empty source")
    threshold = _threshold(grader, notes)
    image = grader.get("image_tag")
    if image is not None:
        bucket = acc.preserved.setdefault("python_image_tags", {})
        if isinstance(bucket, dict):
            bucket[display] = image
        acc.flagged.append(f"`{display}` image_tag has no assertion field; kept in x-openai")
        notes.append("image_tag kept in x-openai; source runs locally, sandboxed, with no network")
    _keep_extras(acc, display, grader, {"type", "name", "source", "pass_threshold", "image_tag"})
    acc.assertions.append(_AssertTpl(kind="python", name=stored, source=source, threshold=threshold))
    _row(acc, display, "python", f"assert.python `{stored}`", "mapped", notes)
    return True


def _map_multi(
    grader: dict[str, Any],
    acc: _Acc,
    *,
    display: str,
    stored: str,
    top_level: bool,
) -> bool:
    subs = grader.get("graders")
    formula = grader.get("calculate_output")
    if not isinstance(subs, dict) or not subs:
        _unmapped(acc, display, "multi", "multi grader has no graders", grader)
        return False
    sub_ok: dict[str, str] = {}
    failed: list[str] = []
    for key, sub in subs.items():
        key_s = str(key)
        child_display = f"{display}.{key_s}"
        child_stored = _unique_ident(child_display, acc.used)
        if _map_one(sub, acc, display=child_display, stored=child_stored, top_level=False):
            sub_ok[key_s] = child_stored
        else:
            failed.append(child_display)
    if not isinstance(formula, str) or not formula.strip():
        _unmapped(acc, display, "multi", "multi grader missing calculate_output", grader)
        return False
    reason = reject_reason(formula, [str(key) for key in subs])
    if reason:
        _unmapped(acc, display, "multi", f"formula too complex: {reason}", grader)
        return False
    if failed:
        _unmapped(
            acc,
            display,
            "multi",
            "formula depends on unmapped sub-grader(s): " + ", ".join(failed),
            grader,
        )
        return False
    mapping = {str(key): sub_ok[str(key)] for key in subs}
    renamed = rename(formula, mapping)
    inputs = [sub_ok[str(key)] for key in subs]
    _keep_extras(acc, display, grader, {"type", "name", "graders", "calculate_output"})
    acc.graders.append(GraderSpec(name=stored, type="multi", inputs=inputs, calculate_output=renamed))
    if top_level:
        acc.metric_names.append(stored)
    _row(acc, display, "multi", f"grader.{stored}", "mapped", [])
    return True


def _unmapped(acc: _Acc, display: str, openai_type: str, reason: str, raw: Any) -> None:
    acc.rows.append(_Row(display, openai_type, "x-openai.unmapped", "unmapped", reason))
    acc.raw_unmapped.append(raw)
    acc.flagged.append(f"unmapped `{display}` ({openai_type}): {reason}")


def _row(acc: _Acc, display: str, openai_type: str, maps_to: str, status: str, notes: list[str]) -> None:
    text = "; ".join(notes)
    acc.rows.append(_Row(display, openai_type, maps_to, status, text))
    if status == "approximated":
        acc.flagged.append(f"approximated `{display}` ({openai_type}): {text}")


def _keep_extras(acc: _Acc, display: str, grader: dict[str, Any], consumed: set[str]) -> None:
    extras = {key: value for key, value in grader.items() if key not in consumed}
    if not extras:
        return
    bucket = acc.preserved.setdefault("grader_extras", {})
    if isinstance(bucket, dict):
        bucket[display] = extras
    acc.flagged.append(f"`{display}` has fields with no suite home; kept in x-openai.preserved.grader_extras")


def _string_kind(operation: str) -> Literal["equals", "not_equals", "contains", "contains_ci"] | None:
    if operation == "eq":
        return "equals"
    if operation in {"ne", "neq"}:
        return "not_equals"
    if operation == "like":
        return "contains"
    if operation == "ilike":
        return "contains_ci"
    return None


def _similarity_metric(metric: str) -> tuple[SimMetric | None, str | None]:
    if metric == "fuzzy_match":
        return "fuzzy_match", None
    if metric == "bleu":
        return "bleu", None
    if metric == "cosine":
        return "cosine", None
    if metric == "rouge_l":
        return "rouge_l", None
    if metric in _ROUGE_N:
        return "rouge_l", f"evaluation_metric {metric} is not supported; using rouge_l"
    if metric in _BLEU_ALIASES:
        return "bleu", f"evaluation_metric {metric} is not supported; using bleu"
    return None, f"unsupported evaluation_metric '{metric}'"


def _threshold(grader: dict[str, Any], notes: list[str]) -> float | None:
    if "pass_threshold" not in grader:
        return None
    value = _as_float(grader.get("pass_threshold"))
    if value is None:
        notes.append("pass_threshold is not a number and was dropped")
        return None
    return value


def _score_range(grader: dict[str, Any]) -> tuple[tuple[float, float], str | None]:
    if "range" not in grader:
        return (0.0, 1.0), None
    raw = grader.get("range")
    if isinstance(raw, (list, tuple)) and len(raw) == 2:
        lo = _as_float(raw[0])
        hi = _as_float(raw[1])
        if lo is not None and hi is not None:
            return (lo, hi), None
    return (0.0, 1.0), "range was not a pair of numbers; using [0, 1]"


def _grader_model(grader: dict[str, Any]) -> tuple[str, list[str]]:
    model = grader.get("model")
    if isinstance(model, str) and model.strip():
        return model, []
    return "default", ["model was missing; using default"]


def _as_messages(raw: Any) -> tuple[list[Message], list[str]]:
    if not isinstance(raw, list):
        return [], ["input is not a list of messages"]
    messages: list[Message] = []
    notes: list[str] = []
    for entry in raw:
        if not isinstance(entry, dict):
            notes.append("skipped a non-object message")
            continue
        role, role_note = _role(entry.get("role"))
        if role_note:
            notes.append(role_note)
        text, dropped = _text_from(entry.get("content"))
        if dropped:
            notes.append("non-text message content was dropped")
        messages.append(Message(role=role, content=text))
    return messages, notes


def _role(value: Any) -> tuple[MsgRole, str | None]:
    role = str(value or "user").strip().lower()
    if role == "system":
        return "system", None
    if role == "developer":
        return "developer", None
    if role == "assistant":
        return "assistant", None
    if role == "user":
        return "user", None
    return "user", f"role {value!r} is not supported; stored as user"


def _text_from(content: Any) -> tuple[str, bool]:
    if content is None:
        return "", False
    if isinstance(content, str):
        return content, False
    if isinstance(content, dict):
        text = content.get("text")
        if isinstance(text, str):
            return text, False
        return "", True
    if isinstance(content, list):
        parts: list[str] = []
        dropped = False
        for part in content:
            text, part_dropped = _text_from(part)
            dropped = dropped or part_dropped
            if text:
                parts.append(text)
        return "\n".join(parts), dropped
    return str(content), True


def _build_cases(items: list[dict[str, Any]], suite_name: str, prompt: _Prompt, acc: _Acc) -> list[Case]:
    cases: list[Case] = []
    used: set[str] = set()
    for index, item in enumerate(items):
        case_id = _case_id(item, suite_name, index, used)
        reference = _case_reference(item, acc)
        case = Case(
            id=case_id,
            input=_case_input(item, prompt, acc),
            reference=reference,
            assert_=[_render_assert(tpl, item, acc) for tpl in acc.assertions],
            origin="imported",
            vars=dict(item),
            tags=["openai"],
        )
        cases.append(case)
    return cases


def _case_id(item: dict[str, Any], suite_name: str, index: int, used: set[str]) -> str:
    token = _id_token(item.get("id")) if "id" in item else None
    base = _slug(token, "") if token else ""
    if not base:
        base = f"{suite_name}-{index:03d}"
    return _unique_exact(base, used)


def _case_input(item: dict[str, Any], prompt: _Prompt, acc: _Acc) -> str:
    if prompt.placeholder:
        return _item_text(item, _INPUT_KEYS)
    rendered = [(message.role, _render(message.content, item, acc)) for message in prompt.messages]
    users = [text for role, text in rendered if role == "user"]
    if users:
        return users[-1]
    if rendered:
        return rendered[-1][1]
    return _item_text(item, _INPUT_KEYS)


def _case_reference(item: dict[str, Any], acc: _Acc) -> str | None:
    if acc.reference_template is not None:
        return _render(acc.reference_template, item, acc)
    for key in _REFERENCE_KEYS:
        if key in item and item[key] is not None:
            return _stringify(item[key])
    return None


def _render_assert(tpl: _AssertTpl, item: dict[str, Any], acc: _Acc) -> Assertion:
    if tpl.kind == "python":
        return Assertion(type="python", source=tpl.source, threshold=tpl.threshold, name=tpl.name)
    if tpl.kind == "similarity":
        return Assertion(
            type="similarity",
            metric=tpl.metric,
            threshold=tpl.threshold,
            value=_render(tpl.reference_template or "", item, acc),
            name=tpl.name,
        )
    return Assertion(
        type=tpl.kind,
        value=_render(tpl.reference_template or "", item, acc),
        name=tpl.name,
    )


def _item_text(item: Mapping[str, Any], keys: tuple[str, ...]) -> str:
    for key in keys:
        if key in item and item[key] is not None:
            return _stringify(item[key])
    return ""


def _render(template: str, item: Mapping[str, Any], acc: _Acc) -> str:
    try:
        return _JINJA.from_string(template).render(item=dict(item))
    except Exception as exc:
        acc.flagged.append(f"template render failed ({exc.__class__.__name__}); left the template unrendered")
        return template


def _attach_recordings(cases: list[Case], items: list[dict[str, Any]], runs: list[dict[str, Any]]) -> int:
    completed = [run for run in _recent(runs) if _is_completed(run)]
    if not completed:
        return 0
    outputs = _dict_list(completed[0].get("output_items"))
    attached = 0
    for case, item in zip(cases, items, strict=True):
        match = _match_output(item, outputs)
        if match is None:
            continue
        raw_sample = match.get("sample")
        sample: dict[str, Any] = raw_sample if isinstance(raw_sample, dict) else {}
        results: dict[str, dict[str, Any]] = {}
        for result in _dict_list(match.get("results")):
            name = result.get("name")
            if not isinstance(name, str) or not name:
                continue
            entry: dict[str, Any] = {}
            if "score" in result:
                entry["score"] = result["score"]
            if "passed" in result:
                entry["passed"] = result["passed"]
            results[name] = entry
        case.meta["x-openai"] = {"recorded_output": _sample_text(sample), "recorded_results": results}
        attached += 1
    return attached


def _match_output(item: dict[str, Any], outputs: list[dict[str, Any]]) -> dict[str, Any] | None:
    if "id" in item and item["id"] is not None:
        wanted = str(item["id"])
        for output in outputs:
            if "datasource_item_id" in output and str(output["datasource_item_id"]) == wanted:
                return output
    for output in outputs:
        source = output.get("datasource_item")
        if isinstance(source, dict) and source == item:
            return output
    return None


def _sample_text(sample: Mapping[str, Any]) -> str:
    output = sample.get("output")
    if isinstance(output, str):
        return output
    if not isinstance(output, list):
        return ""
    assistant: list[str] = []
    other: list[str] = []
    for message in output:
        if isinstance(message, str):
            other.append(message)
            continue
        if not isinstance(message, dict):
            continue
        text, _dropped = _text_from(message.get("content"))
        if not text:
            continue
        if message.get("role") in (None, "assistant"):
            assistant.append(text)
        else:
            other.append(text)
    chosen = assistant or other
    return "\n".join(chosen)


def _is_completed(run: Mapping[str, Any]) -> bool:
    status = run.get("status")
    return isinstance(status, str) and status.strip().lower() == "completed"


def _recent(runs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    decorated = list(enumerate(runs))
    decorated.sort(key=_recency_key, reverse=True)
    return [run for _, run in decorated]


def _recency_key(pair: tuple[int, dict[str, Any]]) -> tuple[float, int]:
    index, run = pair
    created = run.get("created_at")
    stamp = 0.0 if isinstance(created, bool) or not isinstance(created, (int, float)) else float(created)
    return stamp, index


def _target(prompt: _Prompt) -> ModelPromptTarget:
    return ModelPromptTarget(
        model=prompt.model,
        input_messages=list(prompt.messages),
        temperature=prompt.temperature,
        max_tokens=prompt.max_tokens,
        top_p=prompt.top_p,
        seed=prompt.seed,
        replay="fallback",
    )


def _x_openai(ev: Mapping[str, Any], eval_id: str, acc: _Acc) -> dict[str, Any]:
    config = ev.get("data_source_config")
    payload: dict[str, Any] = {
        "eval_id": eval_id,
        "data_source_config": config if isinstance(config, dict) else {},
        "unmapped": list(acc.raw_unmapped),
    }
    metadata = ev.get("metadata")
    if isinstance(metadata, dict) and metadata:
        payload["metadata"] = metadata
    if "created_at" in ev and ev.get("created_at") is not None:
        payload["created_at"] = ev.get("created_at")
    if acc.preserved:
        payload["preserved"] = acc.preserved
    return payload


def _report(
    *,
    eval_name: str,
    eval_id: str,
    suite_name: str,
    imported_on: str,
    prompt: _Prompt,
    rows: list[_Row],
    flagged: list[str],
    runs: list[dict[str, Any]],
) -> str:
    mapped = sum(1 for row in rows if row.status == "mapped")
    approximated = sum(1 for row in rows if row.status == "approximated")
    unmapped = sum(1 for row in rows if row.status == "unmapped")
    lines = [
        f"# Migration report: {eval_name} (`{eval_id}`)",
        "",
        f"Source: OpenAI Evals. Imported {imported_on}. Suite `{suite_name}`.",
        "",
        "## Target",
        "",
        _target_paragraph(prompt),
        "",
        "## Counts",
        "",
        "| Status | Count |",
        "| --- | --- |",
        f"| mapped | {mapped} |",
        f"| approximated | {approximated} |",
        f"| unmapped | {unmapped} |",
        "",
        "## Graders",
        "",
        "| OpenAI grader | Type | Maps to | Status | Notes |",
        "| --- | --- | --- | --- | --- |",
    ]
    if rows:
        for row in rows:
            lines.append(
                "| "
                + " | ".join(
                    _cell(part)
                    for part in (row.name, row.openai_type, row.maps_to, row.status, row.notes or "")
                )
                + " |"
            )
    else:
        lines.append("| — | — | — | — | no testing_criteria |")
    lines.extend(["", "## Unmapped and flagged fields", "", "Nothing was silently dropped.", ""])
    if flagged:
        lines.extend(f"- {item}" for item in flagged)
    else:
        lines.append("No fields were left unmapped.")
    lines.extend(["", "## Historical runs", ""])
    if runs:
        lines.extend(
            [
                "| Run | Model | Status | Passed | Per-criteria pass rate |",
                "| --- | --- | --- | --- | --- |",
            ]
        )
        for run in runs:
            lines.append(
                "| "
                + " | ".join(
                    _cell(part)
                    for part in (
                        _run_label(run),
                        _run_model(run),
                        _as_str(run.get("status")) or "—",
                        _passed_total(run.get("result_counts")),
                        _criteria_rates(run.get("per_testing_criteria_results")),
                    )
                )
                + " |"
            )
    else:
        lines.append("No runs were included in this bundle.")
    lines.extend(
        [
            "",
            "## Next steps",
            "",
            "1. Review the generated suite, then run `evalbot validate`.",
            "2. Run `evalbot run --suite <suite.yaml>`. With no API key, recorded outputs are replayed (`target.replay: fallback`).",
            "3. To score your own service, switch the target to `kind: http`.",
            "",
        ]
    )
    return "\n".join(lines)


def _target_paragraph(prompt: _Prompt) -> str:
    if prompt.placeholder:
        return (
            "The target is a placeholder to edit (or switch to `kind: http`). "
            f"It uses model `{prompt.model}` and a single user message `{{{{ input }}}}`."
        )
    run = prompt.run_label or "the most recent completions run"
    return (
        f"Imported a `model_prompt` target from run `{run}` (model `{prompt.model}`). "
        "`replay: fallback` replays recorded outputs when no API key is set. "
        "Switch to `kind: http` to score your own endpoint."
    )


def _passed_total(counts: Any) -> str:
    if not isinstance(counts, dict):
        return "—"
    total = _as_int(counts.get("total"))
    passed = _as_int(counts.get("passed"))
    if total is None and passed is None:
        return "—"
    return f"{passed or 0}/{total or 0}"


def _criteria_rates(raw: Any) -> str:
    if not isinstance(raw, list) or not raw:
        return "—"
    parts: list[str] = []
    for row in raw:
        if not isinstance(row, dict):
            continue
        name = _as_str(row.get("testing_criteria")) or "criteria"
        passed = _as_int(row.get("passed"))
        failed = _as_int(row.get("failed"))
        if passed is None and failed is None:
            parts.append(name)
            continue
        ok = passed or 0
        bad = failed or 0
        denom = ok + bad
        if denom == 0:
            parts.append(f"{name} 0/0")
        else:
            parts.append(f"{name} {ok}/{denom} ({round(100 * ok / denom)}%)")
    return ", ".join(parts) if parts else "—"


def _run_label(run: Mapping[str, Any]) -> str:
    name = run.get("name")
    if isinstance(name, str) and name.strip():
        return name.strip()
    run_id = run.get("id")
    if isinstance(run_id, str) and run_id.strip():
        return run_id.strip()
    return "run"


def _run_model(run: Mapping[str, Any]) -> str:
    if isinstance(run.get("model"), str) and run["model"]:
        return str(run["model"])
    data_source = run.get("data_source")
    if isinstance(data_source, dict) and isinstance(data_source.get("model"), str) and data_source["model"]:
        return str(data_source["model"])
    return "—"


def _unique_exact(name: str, used: set[str]) -> str:
    if name not in used:
        used.add(name)
        return name
    number = 2
    while f"{name}-{number}" in used:
        number += 1
    chosen = f"{name}-{number}"
    used.add(chosen)
    return chosen


def _unique_ident(raw: str, used: set[str]) -> str:
    base = ident(raw)
    name = base
    number = 2
    while name in used:
        name = f"{base}__{number}"
        number += 1
    used.add(name)
    return name


def _id_token(value: Any) -> str | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (str, int, float)):
        text = str(value).strip()
        return text or None
    return None


def _slug(text: str, fallback: str) -> str:
    slug = _SLUG_RE.sub("-", text.strip().lower()).strip("-")
    return slug or fallback


def _tmpl(value: Any) -> str:
    if isinstance(value, str):
        return value
    if value is None:
        return ""
    return _stringify(value)


def _is_output_text(expr: str) -> bool:
    return re.sub(r"\s+", "", expr) == "{{sample.output_text}}"


def _stringify(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    return str(value)


def _str_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [item if isinstance(item, str) else _stringify(item) for item in value]


def _as_str(value: Any) -> str:
    return value if isinstance(value, str) else ""


def _as_float(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _as_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return None


def _cell(value: object) -> str:
    return str(value).replace("\n", " ").replace("|", "\\|")


def _dedupe(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out


def _redact(text: str, secret: str) -> str:
    if secret and len(secret) >= 8 and secret in text:
        return text.replace(secret, "[redacted]")
    return text
