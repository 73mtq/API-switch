"""模型列表地址推导与 GET /v1/models 请求。"""

from __future__ import annotations

import json
import urllib.error
import urllib.request

from .models import LogFn, Model, parse_models_response, redact

KNOWN_COMPAT_SUFFIXES = [
    "/api/claudecode",
    "/api/anthropic",
    "/apps/anthropic",
    "/api/coding",
    "/claudecode",
    "/anthropic",
    "/step_plan",
    "/coding",
    "/claude",
]


def _noop(_message: str) -> None:
    pass


def ends_with_version_segment(url: str) -> bool:
    last = url.rsplit("/", 1)[-1]
    if not last.startswith("v"):
        return False
    digits = last[1:]
    return bool(digits) and all(char.isdigit() and char.isascii() for char in digits)


def strip_compat_suffix(base_url: str) -> str | None:
    for suffix in KNOWN_COMPAT_SUFFIXES:
        if base_url.endswith(suffix):
            return base_url[: -len(suffix)]
    return None


def build_candidates(base_url: str, is_full_url: bool = False, override: str | None = None) -> list[str]:
    """按端点推导出要尝试的模型列表地址；手工指定的地址优先且不再推导。"""
    if override and override.strip():
        return [override.strip()]

    trimmed = (base_url or "").strip().rstrip("/")
    if not trimmed:
        raise ValueError("端点地址为空")

    candidates: list[str] = []

    if is_full_url:
        index = trimmed.find("/v1/")
        if index != -1:
            candidates.append(trimmed[:index] + "/v1/models")
        else:
            index = trimmed.rfind("/")
            root = trimmed[:index] if index != -1 else ""
            if root and "://" in root and len(root) > root.find("://") + 3:
                candidates.append(root + "/v1/models")
        if not candidates:
            raise ValueError("无法从完整 URL 推导模型列表地址")
        return _dedupe(candidates)

    if trimmed.endswith("/models"):
        candidates.append(trimmed)
    elif ends_with_version_segment(trimmed):
        candidates.append(trimmed + "/models")
        if not trimmed.endswith("/v1"):
            candidates.append(trimmed + "/v1/models")
    else:
        candidates.append(trimmed + "/v1/models")

    stripped = strip_compat_suffix(trimmed)
    if stripped:
        root = stripped.rstrip("/")
        if root and "://" in root:
            candidates.append(root + "/v1/models")
            candidates.append(root + "/models")

    return _dedupe(candidates)


def _dedupe(items: list[str]) -> list[str]:
    out: list[str] = []
    for item in items:
        if item not in out:
            out.append(item)
    return out


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(req.full_url, code, f"redirect to {newurl}", headers, fp)


def _auth_headers(api_key: str, api_format: str | None) -> dict[str, str]:
    if not api_key:
        return {}
    if api_format == "anthropic":
        return {"x-api-key": api_key}
    if api_format == "google":
        return {"x-goog-api-key": api_key}
    return {"Authorization": f"Bearer {api_key}"}


def _error_detail(exc: urllib.error.HTTPError, secrets: list[str]) -> str:
    if exc.code in (301, 302, 303, 307, 308):
        return f"{exc.code} 重定向（视为失败）"
    try:
        detail = exc.read().decode("utf-8", errors="replace")[:200]
    except Exception:
        detail = ""
    return f"HTTP {exc.code} {redact(detail, secrets)}".strip()


def fetch_models(
    base_url: str,
    api_key: str,
    *,
    is_full_url: bool = False,
    models_url: str | None = None,
    user_agent: str | None = None,
    api_format: str | None = None,
    timeout: float = 15.0,
    log: LogFn = _noop,
) -> tuple[list[Model], list[str]]:
    """依次尝试候选地址；404 / 405 继续下一个，其他状态直接报错。"""
    candidates = build_candidates(base_url, is_full_url, models_url)
    secrets = [api_key] if api_key else []
    logs: list[str] = []
    last_error = ""

    opener = urllib.request.build_opener(_NoRedirect)

    for url in candidates:
        target = url if "?" in url else f"{url}?limit=1000"
        headers = {"Accept": "application/json", **_auth_headers(api_key, api_format)}
        if user_agent:
            headers["User-Agent"] = user_agent

        logs.append(f"GET {redact(target, secrets)}")
        log(logs[-1])

        request = urllib.request.Request(target, headers=headers, method="GET")
        try:
            with opener.open(request, timeout=timeout) as response:
                body = response.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            message = _error_detail(exc, secrets)
            logs.append(f"  → {message}")
            log(logs[-1])
            if exc.code in (404, 405):
                last_error = message
                continue
            raise RuntimeError(f"{target} 请求失败：{message}") from exc
        except Exception as exc:
            message = f"请求失败：{exc}"
            logs.append(f"  → {message}")
            log(logs[-1])
            raise RuntimeError(f"{target} {message}") from exc

        try:
            payload = json.loads(body)
        except json.JSONDecodeError as exc:
            raise RuntimeError(f"{target} 返回内容不是 JSON：{exc}\n前 200 字符：{body[:200]}") from exc

        models = parse_models_response(payload)
        logs.append(f"  → 200，解析到 {len(models)} 个模型")
        log(logs[-1])
        return models, logs

    raise RuntimeError(f"所有候选地址都失败：{last_error or '未知错误'}")
