"""Request one evidence-based hint from a published AgentArts workflow."""

import json
import hint_guard
import logging
import os
import re
import socket
import threading
import time
from collections import deque
from datetime import datetime, timezone
from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from uuid import uuid4

from deepseek import DEFAULT_URL as DEEPSEEK_DEFAULT_URL, InvalidDeepSeekEndpoint, invoke as invoke_deepseek
from exercise import EXERCISES
from tencent import DEFAULT_URL as TENCENT_DEFAULT_URL, InvalidTencentEndpoint, invoke as invoke_tencent


_LOG = logging.getLogger(__name__)
_DEFAULT_TIMEOUT = 8.0


def _configured_timeout(raw=None):
    """Read AI_TIMEOUT; invalid or out-of-range values fall back to 8 seconds."""
    raw = os.environ.get("AI_TIMEOUT", "") if raw is None else raw
    try:
        value = float(str(raw).strip())
    except ValueError:
        return _DEFAULT_TIMEOUT
    return value if 1 <= value <= 120 else _DEFAULT_TIMEOUT


_TIMEOUT = _configured_timeout()


def refresh_timeout():
    """Re-read AI_TIMEOUT after a late .env load and return the effective seconds."""
    global _TIMEOUT
    _TIMEOUT = _configured_timeout()
    return _TIMEOUT


_MAX_STREAM_BYTES = 128 * 1024
_MAX_HINT_LENGTH = 240  # one sentence is enough to point at the next check
_EXECUTION_ID = re.compile(r"[A-Za-z0-9_.:-]{1,100}")
_SOLUTION = re.compile(r"```|\b(?:def|return)\s+|\bsum\s*\([^)]*\)\s*/\s*len\s*\(", re.I | re.ASCII)
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def _local_exercises():
    """All locally gradable teaching exercises eligible for cloud hints (excludes remote Luogu catalog)."""
    return frozenset(
        exercise_id for exercise_id, item in EXERCISES.items()
        if item.get("engine") != "luogu_remote"
    )


_DEFAULT_CLOUD_EXERCISES = _local_exercises()


class InvalidEndpoint(ValueError):
    """Raised when the configured workflow URL cannot be called safely."""


class WorkflowFailure(Exception):
    """Cloud execution failed; keep only bounded, non-content identifiers."""

    def __init__(self, code=None, node_id=None, execution_id=None):
        super().__init__("workflow execution failed")
        def identifier(value):
            if isinstance(value, int) and not isinstance(value, bool):
                value = str(value)
            return value if isinstance(value, str) and _EXECUTION_ID.fullmatch(value) else None
        self.code = identifier(code)
        self.node_id = identifier(node_id)
        self.execution_id = identifier(execution_id)


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_OPENER = build_opener(_NoRedirect)
_TRACE_LOCK = threading.Lock()
_RECENT_TRACES = deque(maxlen=20)


def _record_trace(entry):
    with _TRACE_LOCK:
        _RECENT_TRACES.appendleft(dict(entry))


def recent_traces():
    """Return recent sanitized hint telemetry entries, newest first."""
    with _TRACE_LOCK:
        return list(_RECENT_TRACES)


def provider_status():
    """Return sanitized cloud provider configuration and readiness status."""
    provider = os.environ.get("AI_PROVIDER", "agentarts").strip().lower()
    if provider == "tencent":
        url = os.environ.get("TENCENT_API_URL", "").strip() or TENCENT_DEFAULT_URL
        api_key = os.environ.get("TENCENT_API_KEY", "").strip()
        model = os.environ.get("TENCENT_MODEL", "").strip()
        configured = bool(url and api_key and model)
    elif provider == "deepseek":
        url = os.environ.get("DEEPSEEK_API_URL", "").strip() or DEEPSEEK_DEFAULT_URL
        api_key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
        model = os.environ.get("DEEPSEEK_MODEL", "").strip()
        configured = bool(url and api_key and model)
    elif provider == "agentarts":
        url = os.environ.get("AGENTARTS_WORKFLOW_URL", "").strip()
        api_key = os.environ.get("AGENTARTS_API_KEY", "").strip()
        # Workflow model is chosen in the AgentArts console; default reflects the 2026-11-10 paired report.
        model = os.environ.get("AGENTARTS_MODEL", "").strip() or "DeepSeek-V4.1-Flash-1017"
        configured = bool(url and api_key)
    else:
        model = ""
        configured = False
    cloud = _cloud_exercises()
    protection = os.environ.get("AI_HINT_PROTECTION", "0").strip() == "1"
    return {
        "provider": provider,
        "configured": configured,
        "model": model if configured else "",
        "timeout_seconds": _TIMEOUT,
        "protection_enabled": protection,
        "cloud_exercises": sorted(cloud) if cloud is not None else [],
        "cloud_exercises_valid": cloud is not None,
        "guard": hint_guard.GUARD.stats(),
    }


def _workflow_result(response, deadline, on_progress=None):
    remaining = _MAX_STREAM_BYTES
    failure = None
    nodes_seen = 0
    hint_stage_sent = False

    def emit(step, label):
        if on_progress is not None:
            try:
                on_progress(step, label)
            except Exception:
                pass

    while remaining > 0:
        line = response.readline(remaining + 1)
        if time.monotonic() >= deadline:
            raise TimeoutError
        remaining -= len(line)
        if not line or remaining < 0:
            break
        if not line.startswith(b"data:"):
            continue
        event = json.loads(line[5:])
        if not isinstance(event, dict) or event.get("event") == "end":
            break
        event_type = event.get("event")
        if event_type in ("node_started", "node_finished"):
            node_data = event.get("data") if isinstance(event.get("data"), dict) else {}
            title = str(node_data.get("title") or node_data.get("node_name") or "")
            if event_type == "node_started":
                nodes_seen += 1
            if not hint_stage_sent and ("教学" in title or "提示" in title or nodes_seen >= 2 or event_type == "node_finished"):
                hint_stage_sent = True
                emit("hint", "教学提示")
            elif nodes_seen == 1 and event_type == "node_started":
                emit("diagnose", "云端诊断")
            continue
        if event_type in ("error", "exception"):
            error_data = event.get("data")
            error_data = error_data if isinstance(error_data, dict) else {}
            failure = WorkflowFailure(error_data.get("error_code", error_data.get("code")),
                                      error_data.get("node_id"), error_data.get("execution_id"))
            continue
        if event_type != "workflow_finished":
            continue
        data = event.get("data")
        if not isinstance(data, dict):
            break
        status = data.get("status")
        outputs = data.get("outputs")
        if failure is not None or (isinstance(status, dict) and status.get("desc") == "failed"):
            failure = WorkflowFailure(failure.code if failure else data.get("error_code"),
                                      failure.node_id if failure else None,
                                      data.get("execution_id"))
            raise failure
        if (
            isinstance(status, dict) and status.get("code") == 1
            and status.get("desc") == "succeeded" and isinstance(outputs, dict)
        ):
            execution_id = data.get("execution_id")
            if not isinstance(execution_id, str) or not _EXECUTION_ID.fullmatch(execution_id):
                execution_id = None
            emit("validate", "安全校验")
            return outputs.get("user_fields"), execution_id
        break
    if failure is not None:
        raise failure
    return None, None


def _require_supported_endpoint(url):
    """Reject anything that would send the runtime API key over a clear-text channel."""
    parsed = urlsplit(url)
    if parsed.scheme not in ("https", "http") or not parsed.hostname or parsed.username is not None:
        raise InvalidEndpoint("invalid endpoint")
    if parsed.scheme == "http" and parsed.hostname not in _LOOPBACK_HOSTS:
        raise InvalidEndpoint("invalid endpoint")


def _cloud_exercises():
    """Exercises whose hints may go to the workflow; setting the switch narrows the default.

    All locally gradable exercises (28 by default) leave the machine unless narrowed via
    AGENTARTS_EXERCISES (or set to 'all' / '*'). A one-exercise set keeps the documented
    three-field payload for older workflows.
    """
    local_ids = _local_exercises()
    raw = os.environ.get("AGENTARTS_EXERCISES", "").strip()
    if not raw or raw.lower() in ("all", "*"):
        return local_ids
    names = {name.strip() for name in raw.split(",") if name.strip()}
    return None if names - local_ids else (names or local_ids)


def _invoke(url, api_key, request_id, title, evidence, level, exercise_id=None, on_progress=None):
    _require_supported_endpoint(url)
    inputs = {
        "exercise_title": title,
        "evidence_json": json.dumps(evidence, ensure_ascii=False),
        "hint_level": level,
    }
    if exercise_id is not None:
        inputs["exercise_id"] = exercise_id
    query = os.environ.get("AGENTARTS_QUERY", "").strip()
    if query:
        inputs["query"] = query
    body = {"inputs": inputs}
    request = Request(url, json.dumps(body, ensure_ascii=False).encode("utf-8"), headers={
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "Accept": "text/event-stream",
        "x-hw-agentarts-session-id": request_id,
        "X-Request-Id": request_id,
        "X-Invoke-Mode": "published",
    }, method="POST")
    deadline = time.monotonic() + _TIMEOUT
    with _OPENER.open(request, timeout=_TIMEOUT) as response:
        return _workflow_result(response, deadline, on_progress=on_progress)


def evidence_payload(result):
    """Failure evidence plus structural facts; never the student's source text."""
    evidence = {"cases": [case for case in result["cases"] if case["status"] != "passed"],
                "diagnosis": result["diagnosis"]}
    if isinstance(result.get("code_shape"), dict):
        evidence["code_shape"] = result["code_shape"]
    return evidence


def get_hint(exercise_id, result, level, on_progress=None):
    """Select a hint for an already validated failing submission."""
    start = time.monotonic()
    request_id = uuid4().hex

    def emit(step, label):
        if on_progress is not None:
            try:
                on_progress(step, label, round((time.monotonic() - start) * 1000))
            except Exception:
                pass

    emit("extract", "提取证据")
    failed = [case for case in result["cases"] if case["status"] != "passed"]
    evidence = evidence_payload(result)
    reply = {
        "hint": result["hints"][level - 1], "case_id": failed[0]["id"],
        "source": "local", "request_id": request_id,
    }
    provider = os.environ.get("AI_PROVIDER", "agentarts").strip().lower()
    url = os.environ.get("AGENTARTS_WORKFLOW_URL", "").strip()
    api_key = os.environ.get("AGENTARTS_API_KEY", "").strip()
    model = ""
    if provider == "tencent":
        url = os.environ.get("TENCENT_API_URL", "").strip() or TENCENT_DEFAULT_URL
        api_key = os.environ.get("TENCENT_API_KEY", "").strip()
        model = os.environ.get("TENCENT_MODEL", "").strip()
    elif provider == "deepseek":
        url = os.environ.get("DEEPSEEK_API_URL", "").strip() or DEEPSEEK_DEFAULT_URL
        api_key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
        model = os.environ.get("DEEPSEEK_MODEL", "").strip()
    execution_id = None
    cloud = _cloud_exercises()
    reason = "invalid_exercises" if cloud is None else ("local_exercise" if exercise_id not in cloud else "not_configured")
    if provider not in ("agentarts", "tencent", "deepseek"):
        reason = "invalid_provider"
    elif cloud is not None and exercise_id in cloud and url and api_key and (provider == "agentarts" or model):
        guard = None
        key = None
        if os.environ.get("AI_HINT_PROTECTION", "0").strip() == "1":
            guard = hint_guard.GUARD
            key = hint_guard.cache_key(provider, model, url, api_key, exercise_id,
                                       evidence, level)
            status, cached = guard.begin(key)
            if status != "allowed":
                if status == "cached":
                    reply.update(cached, cache_hit=True)
                    reason = None
                else:
                    reason = status
                elapsed_ms = round((time.monotonic() - start) * 1000)
                reply.update(fallback_reason=reason, elapsed_ms=elapsed_ms)
                reply.setdefault("execution_id", None)
                emit("validate", "安全校验")
                log_entry = {
                    "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    "request_id": request_id, "source": reply["source"],
                    "exercise_id": exercise_id, "level": level,
                    "elapsed_ms": elapsed_ms,
                    "fallback_reason": reason, "execution_id": reply["execution_id"],
                    "cache_hit": status == "cached",
                }
                _record_trace(log_entry)
                _LOG.info(json.dumps(log_entry))
                return reply
        try:
            emit("diagnose", "云端诊断")
            if provider == "tencent":
                fields, execution_id = invoke_tencent(
                    _OPENER, url, api_key, model, request_id, EXERCISES[exercise_id]["title"],
                    evidence, level, exercise_id, _TIMEOUT)
                emit("hint", "教学提示")
            elif provider == "deepseek":
                fields, execution_id = invoke_deepseek(
                    _OPENER, url, api_key, model, request_id, EXERCISES[exercise_id]["title"],
                    evidence, level, exercise_id, _TIMEOUT)
                emit("hint", "教学提示")
            else:
                fields, execution_id = _invoke(url, api_key, request_id, EXERCISES[exercise_id]["title"],
                                           evidence, level,
                                           exercise_id if len(cloud) > 1 else None,
                                           on_progress=lambda s, l: emit(s, l))
            emit("validate", "安全校验")
            hint = fields.get("hint") if isinstance(fields, dict) else None
            case_id = fields.get("case_id") if isinstance(fields, dict) else None
            if (isinstance(hint, str) and 0 < len(hint.strip()) <= _MAX_HINT_LENGTH and len(hint.strip().splitlines()) == 1
                    and not _SOLUTION.search(hint) and case_id in [case["id"] for case in failed]):
                reply.update(hint=hint.strip(), case_id=case_id, source=provider)
                reason = None
            else:
                reason = "invalid_output"
        except WorkflowFailure as error:
            reason = "workflow_failed"
            execution_id = error.execution_id
            reply.update(cloud_error_code=error.code, failed_node_id=error.node_id)
        except HTTPError as error:
            error.close()
            reason = "http_error"
        except (TimeoutError, socket.timeout):
            reason = "timeout"
        except URLError as error:
            reason = "timeout" if isinstance(error.reason, (TimeoutError, socket.timeout)) else "connection_error"
        except (OSError, HTTPException):
            reason = "connection_error"
        except (InvalidEndpoint, InvalidTencentEndpoint, InvalidDeepSeekEndpoint):
            reason = "invalid_endpoint"
        except (ValueError, RecursionError):
            reason = "invalid_response"
        finally:
            if guard is not None:
                guard.finish(key, {"hint": reply["hint"], "case_id": reply["case_id"],
                    "source": reply["source"], "execution_id": execution_id} if reason is None else None)
    else:
        emit("validate", "安全校验")
    elapsed_ms = round((time.monotonic() - start) * 1000)
    reply["fallback_reason"] = reason
    reply["execution_id"] = execution_id
    reply["elapsed_ms"] = elapsed_ms
    log_entry = {
        "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "request_id": request_id, "source": reply["source"],
        "exercise_id": exercise_id, "level": level,
        "elapsed_ms": elapsed_ms,
        "fallback_reason": reason, "execution_id": execution_id,
        "cloud_error_code": reply.get("cloud_error_code"), "failed_node_id": reply.get("failed_node_id"),
    }
    _record_trace(log_entry)
    _LOG.info(json.dumps(log_entry))
    return reply
