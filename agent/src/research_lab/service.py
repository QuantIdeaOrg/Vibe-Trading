"""Persisted research jobs and the single dispatch path for every surface."""

from __future__ import annotations

import json
import os
import re
import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from src.config.paths import get_runs_dir
from src.research_lab.execution import constructor_defaults, source_run
from src.research_lab.models import REQUEST_MODELS

#: Actions that read an existing run and therefore need a resolvable ``run_dir``.
#:
#: Checked by action rather than by ``hasattr(request, "run_dir")``. That test
#: became always-true once MiningRequest grew a ``run_dir`` field to tolerate a
#: model passing one in, and ``source_run(None)`` raises TypeError — so a mining
#: job submitted without a run directory failed before doing any work. Whether a
#: request *has* the field and whether the action *needs* it are different
#: questions.
SOURCE_ACTIONS = frozenset({"cost_sensitivity", "walk_forward", "replay"})


def _panel_as_of() -> str:
    """Last session the local warehouse holds, for artifact provenance.

    Recorded as the data cutoff rather than the wall-clock date on purpose: on a
    Sunday the warehouse still ends on Friday, and a record claiming Sunday data
    would misrepresent when the numbers were measured.

    Returns:
        ``YYYY-MM-DD``, or today's date when the warehouse cannot be read.
    """
    from datetime import date

    try:
        from src.data_gateway.local_ingest import reader
        from src.data_gateway.local_ingest.settings import load_settings

        stats = reader.stats("daily_kline", settings=load_settings())
        if stats.latest:
            return str(stats.latest)
    except Exception:  # noqa: BLE001 - provenance is a nicety, not a precondition
        pass
    return date.today().isoformat()
from src.utils.process import pid_is_running


def _write(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + f".{uuid.uuid4().hex}.tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
    os.replace(temporary, path)


def job_root(job_id: str) -> Path:
    """Resolve a generated job ID without accepting a filesystem path."""
    if not re.fullmatch(r"[a-f0-9]{32}", job_id):
        raise ValueError("invalid research job identifier")
    return get_runs_dir() / f"study-{job_id}"


def catalog() -> dict:
    """List reusable run inputs, constructor parameters and replay tasks."""
    from evals.harness.suite import list_cases

    rows = []
    runs = get_runs_dir()
    if runs.exists():
        for root in sorted(runs.iterdir(), reverse=True):
            if not root.is_dir() or root.name.startswith("study-"):
                continue
            try:
                source_run(str(root))
                if any(
                    not (root / relative).resolve().is_relative_to(root.resolve())
                    for relative in ("config.json", "code/signal_engine.py", "req.json", "trace.jsonl")
                ):
                    continue
                config = json.loads((root / "config.json").read_text(encoding="utf-8")) if (root / "config.json").is_file() else {}
                if not isinstance(config, dict):
                    continue
                if not config and not (root / "req.json").is_file():
                    continue
                codes = config.get("codes", [])
                parameters = config.get("signal_parameters", {})
                if not isinstance(codes, list) or not all(isinstance(code, str) for code in codes):
                    continue
                if not isinstance(parameters, dict):
                    continue
                signal = root / "code/signal_engine.py"
                row = {
                    "id": root.name,
                    "codes": codes,
                    "start_date": config.get("start_date"),
                    "end_date": config.get("end_date"),
                    "has_prices": bool(codes)
                    and (root / "run_card.json").is_file()
                    and all((root / f"artifacts/ohlcv_{code.removeprefix('local:')}.csv").is_file() for code in codes),
                    "has_trace": (root / "trace.jsonl").is_file(),
                    "parameters": {
                        **(constructor_defaults(signal.read_text(encoding="utf-8")) if signal.is_file() else {}),
                        **parameters,
                    },
                }
                json.dumps(row, ensure_ascii=False, allow_nan=False).encode("utf-8")
                rows.append(row)
            except (OSError, TypeError, ValueError, SyntaxError):
                continue
            if len(rows) >= 200:
                break
    return {"runs": rows, "cases": list_cases()}


#: Error fragments that point at the environment rather than the request.
#:
#: A retry re-runs the same request against the same data, so it can only help
#: when the cause was temporary: a killed worker, a rate limit, a dropped
#: connection. A malformed request or a missing dataset fails identically the
#: second time, and offering a button that cannot work is worse than offering
#: none — it turns one failed run into two.
_TRANSIENT_MARKERS = (
    "interrupted",
    "timeout",
    "timed out",
    "rate limit",
    "frequency",
    "quota",
    "connection",
    "temporarily",
    "too many requests",
    "503",
    "502",
)


def is_retryable(error: str | None) -> bool:
    """Whether a failure could plausibly succeed on a second attempt.

    Deliberately a message check rather than an exception-type check: the job
    state is written by one process and read by another, sometimes after a
    restart, so the only thing that survives is the text.

    Args:
        error: The recorded failure message.

    Returns:
        True when the message names a temporary cause.
    """
    text = (error or "").lower()
    return any(marker in text for marker in _TRANSIENT_MARKERS)


def _retryable(state: dict[str, Any], status: str | None = None) -> bool:
    """Whether a job's failure could be fixed by running it again.

    Falls back to inspecting the message when the field is absent. Jobs failed
    by an earlier build have no ``retryable`` key, and reading that absence as
    "no" would leave exactly the failures this feature exists for — an
    interrupted worker — without a button.

    Args:
        state: Job state, possibly written before the field existed.
        status: Effective status when the caller has already corrected it, as
            the list does for a worker that died without writing a final state.

    Returns:
        True when a retry is worth offering.
    """
    if state.get("retryable") is not None:
        return bool(state["retryable"])
    effective = status or state.get("status")
    return effective == "failed" and is_retryable(state.get("error"))


def create_job(action: str, payload: dict[str, Any]) -> dict:
    """Validate a request and save its immutable submission before execution."""
    if action not in REQUEST_MODELS:
        raise ValueError("unknown research action")
    request = REQUEST_MODELS[action].model_validate(payload)
    if action in SOURCE_ACTIONS:
        root = source_run(getattr(request, "run_dir", None))
        if not root.is_dir():
            raise ValueError("source run does not exist")
    identifier = uuid.uuid4().hex
    root = job_root(identifier)
    now = datetime.now(timezone.utc).isoformat()
    state = {
        "id": identifier,
        "action": action,
        "status": "pending",
        "created_at": now,
        "request": request.model_dump(),
        "progress": None,
        "owner_pid": os.getpid(),
    }
    _write(root / "study.json", state)
    return state


def _round_index(path: Path) -> int:
    """Sort key for ``round-N.json``; plain name order would put 10 before 2.

    Args:
        path: A round file.

    Returns:
        The numeric round index, or 0 when the name does not parse.
    """
    try:
        return int(path.stem.split("-")[1])
    except (IndexError, ValueError):
        return 0


def _attach_mining_progress(identifier: str, state: dict[str, Any]) -> None:
    """Attach per-round progress for a mining job, in place.

    The loop already writes ``round-N.json`` as each round finishes, so the files
    exist during the run — this reads what is there instead of waiting for
    ``report.json``. Without it the client sees only the scalar ``progress`` and
    cannot render a timeline until the job ends, which on a five-round run means
    fifteen to fifty minutes of a blank panel.

    Args:
        identifier: Job id.
        state: Job state to extend.
    """
    if state.get("action") != "factor_mining":
        return
    mining_dir = job_root(identifier) / "mining"
    if not mining_dir.is_dir():
        return

    rounds = []
    for path in sorted(mining_dir.glob("round-*.json"), key=_round_index):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            # A file caught mid-write is not worth failing the poll over; the
            # next poll a few seconds later will read it whole.
            continue

        # Drop the module source before it reaches the client. It is tens of
        # lines per candidate, the timeline never renders it, and this payload
        # is re-sent on every poll of a run that may last fifty minutes.
        for candidate in data.get("candidates") or []:
            candidate.pop("code", None)
        rounds.append(data)
    if rounds:
        state["rounds"] = rounds


def list_jobs(action: str | None = None, limit: int = 20) -> list[dict]:
    """List recent research jobs, newest first.

    ``catalog`` deliberately skips ``study-*`` directories — it lists backtest
    runs to feed the four actions that read one. That left the fifth action,
    factor mining, with no way to be found: a job existed on disk and in the
    sidebar's page, but the page only ever loaded one if the URL already named
    it. Starting a run and losing its id meant losing the run.

    Reads only ``study.json``, which is small and written atomically, so this
    stays cheap even with a few hundred jobs on disk.

    Args:
        action: Restrict to one action, or None for all.
        limit: Maximum rows to return.

    Returns:
        State dicts, newest first. Rounds and results are omitted — the caller
        fetches those for the job it actually opens.
    """
    rows: list[dict[str, Any]] = []
    runs = get_runs_dir()
    if not runs.exists():
        return rows

    for root in runs.iterdir():
        if not root.is_dir() or not root.name.startswith("study-"):
            continue
        study = root / "study.json"
        if not study.is_file():
            continue
        try:
            state = json.loads(study.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            # A half-written state file is not worth failing the listing over.
            continue
        if action and state.get("action") != action:
            continue

        status = state.get("status")
        # A pending job whose worker is gone will never start. `get_job` already
        # rewrites it to failed when read, and the list must agree — otherwise
        # the newest row looks like it is about to run and the reader waits.
        if status in {"pending", "running"} and not pid_is_running(state.get("owner_pid")):
            status = "failed"

        # How far a run actually got, as opposed to how many rounds it asked
        # for. A list that shows only the request cannot distinguish a job that
        # finished two rounds from one that died on the first.
        mining_dir = root / "mining"
        round_files = (
            sorted(mining_dir.glob("round-*.json"), key=_round_index)
            if mining_dir.is_dir()
            else []
        )

        # What the run actually asked. Requests alone do not distinguish jobs:
        # five runs of "csi300, volatility, 2 rounds" are identical on paper and
        # differ entirely in the hypothesis each one tested. Only the first
        # round is read — enough for a headline, and one file instead of all.
        headline = ""
        factor_ids: list[str] = []
        if round_files:
            try:
                first_round = json.loads(round_files[0].read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                first_round = {}
            candidates = first_round.get("candidates") or []
            if candidates:
                headline = str(candidates[0].get("hypothesis") or "")
                factor_ids = [
                    str(candidate.get("factor_id"))
                    for candidate in candidates
                    if candidate.get("factor_id")
                ]

        rows.append(
            {
                "id": state.get("id") or root.name[len("study-") :],
                "action": state.get("action"),
                "status": status,
                "created_at": state.get("created_at"),
                "request": state.get("request") or {},
                "error": state.get("error"),
                # Whether a retry could help. Passed the corrected status so a
                # job whose worker died is judged on what it now is, not on the
                # running state it was frozen in.
                "retryable": _retryable(state, status),
                "round_count": len(round_files),
                "headline": headline,
                "factor_ids": factor_ids,
            }
        )

    rows.sort(key=lambda row: str(row.get("created_at") or ""), reverse=True)
    return rows[:limit]


def get_job(identifier: str) -> dict:
    """Read progress and the completed report without starting any work."""
    path = job_root(identifier) / "study.json"
    if not path.is_file():
        raise ValueError("research job not found")
    # Encoding is explicit: these files carry the user's own words, which are
    # often not ASCII. Defaulting to the platform encoding makes a job whose
    # prompt contained Chinese unreadable on Windows, and the resulting
    # UnicodeDecodeError surfaced as a 404 — a request that had in fact been
    # stored correctly.
    state = json.loads(path.read_text(encoding="utf-8"))
    if state["status"] in {"pending", "running"} and not pid_is_running(state["owner_pid"]):
        latest = json.loads(path.read_text(encoding="utf-8"))
        if latest["status"] not in {"pending", "running"} or latest["owner_pid"] != state["owner_pid"]:
            return latest
        state = latest
        report_path = path.with_name("report.json")
        # The worker commits the report before updating the job status.
        if state["status"] == "running" and report_path.is_file():
            state.update(
                status="completed",
                result=json.loads(report_path.read_text(encoding="utf-8")),
                finished_at=datetime.fromtimestamp(report_path.stat().st_mtime, timezone.utc).isoformat(),
            )
        else:
            # A killed worker is always retryable: nothing about the request or
            # the data was at fault. The message no longer tells the reader to
            # start a new job, because the retry runs this one again.
            state.update(
                status="failed",
                error="Research worker was interrupted before finishing.",
                retryable=True,
                finished_at=datetime.now(timezone.utc).isoformat(),
            )
        _write(path, state)
    # Outside the recovery branch: a job that finished normally never enters it,
    # and it used to fall off the end of the function returning None.
    _attach_mining_progress(identifier, state)
    return state


def execute_job(identifier: str) -> dict:
    """Execute one persisted request; failures remain visible after completion."""
    root = job_root(identifier)
    state = get_job(identifier)
    if state["status"] != "pending":
        return state
    try:
        descriptor = os.open(root / "execution.lock", os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        return get_job(identifier)
    os.close(descriptor)
    state["owner_pid"] = os.getpid()
    state["status"] = "running"
    _write(root / "study.json", state)

    def progress(value):
        state["progress"] = value
        _write(root / "study.json", state)

    try:
        action = state["action"]
        request = REQUEST_MODELS[action].model_validate(state["request"])
        if action == "cost_sensitivity":
            from src.research_lab.studies import cost_sensitivity

            result = cost_sensitivity(request, root, progress)
        elif action == "walk_forward":
            from src.research_lab.studies import walk_forward

            result = walk_forward(request, root, progress)
        elif action == "factor_audit":
            from src.factors.audit import audit_factors

            result = audit_factors(request.alpha_ids)
        elif action == "factor_mining":
            from src.factor_mining.loop import run_mining

            # Artifacts land inside the job directory, so a mining run is
            # inspectable through the same job/report envelope as every other
            # action rather than scattered under a home directory.
            result = run_mining(
                universe=request.universe,
                rounds=request.rounds,
                candidates=request.candidates,
                horizon=request.horizon,
                theme=request.theme,
                exclude_themes=request.exclude_themes,
                objective=request.objective,
                output_dir=root / "mining",
            )
            # Every other action's report carries a `kind` discriminator that the
            # client switches on. The mining loop returns its own envelope and
            # has no reason to know about the lab's wire format, so it is added
            # here rather than inside the loop.
            result["kind"] = "factor_mining"

            # Record each hypothesis as a research artifact. The report stays
            # authoritative for this run; the artifacts are what survive it —
            # without them a refuted idea exists only until the job directory is
            # cleaned up, and the next propose call cannot know it was tried.
            from src.factor_mining.artifacts import record_mining_artifacts

            record_mining_artifacts(
                job_id=identifier,
                universe=request.universe,
                rounds=result.get("rounds") or [],
                data_as_of=_panel_as_of(),
            )
        else:
            from evals.harness.suite import replay_run

            result = replay_run(
                source_run(request.run_dir),
                request.case_ids,
                source_run(request.trace_dir) if request.trace_dir else None,
            )
        _write(root / "report.json", result)
        state.update(status="completed", result=result)
    except Exception as exc:
        from src.tools.redaction import redact_text

        message = redact_text(str(exc))
        state.update(status="failed", error=message, retryable=is_retryable(message))
    state["finished_at"] = datetime.now(timezone.utc).isoformat()
    _write(root / "study.json", state)
    (root / "execution.lock").unlink(missing_ok=True)
    return state


def retry_job(identifier: str) -> dict:
    """Reset a failed job so it runs again under the same id.

    The same job, not a copy. The request is unchanged, the artifacts land in
    the same directory, and any link already pointing at the job stays valid.
    Creating a second job for a retry would put the same run in the list twice
    with neither copy authoritative — and the reader would have to work out
    which one to believe.

    Args:
        identifier: Job to retry.

    Returns:
        The reset state, ready for ``execute_job``.

    Raises:
        ValueError: The job is missing, not failed, or failed for a reason that
            a second attempt cannot change.
    """
    if not re.fullmatch(r"[a-f0-9]{32}", identifier):
        raise ValueError("invalid research job identifier")
    root = job_root(identifier)
    state = get_job(identifier)
    if state["status"] != "failed":
        raise ValueError(f"only a failed job can be retried, not {state['status']}")
    if not _retryable(state):
        raise ValueError(
            f"this failure cannot be fixed by retrying: {state.get('error') or 'unknown reason'}"
        )

    # Clear what the failed attempt left behind. The lock would otherwise make
    # execute_job skip the run, and a stale round-N.json would let the report
    # mix rounds from two attempts.
    (root / "execution.lock").unlink(missing_ok=True)
    (root / "report.json").unlink(missing_ok=True)
    shutil.rmtree(root / "mining", ignore_errors=True)

    # `request` is deliberately absent from this update. It holds what the run
    # was asked for — including `user_prompt`, the operator's own wording, which
    # no other field can reconstruct: `theme` and `exclude_themes` are the
    # model's reading of that sentence, and they lose what it actually said.
    # Resetting them would make a retry look like a fresh, unexplained attempt.
    state.update(
        status="pending",
        error=None,
        retryable=None,
        progress=None,
        finished_at=None,
        result=None,
        owner_pid=os.getpid(),
    )
    _write(root / "study.json", state)
    return state


def run(action: str, payload: dict) -> dict:
    """Run synchronously for CLI and agent callers using the same job contract."""
    return execute_job(create_job(action, payload)["id"])
