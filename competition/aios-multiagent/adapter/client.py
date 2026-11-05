"""Fail-closed HTTP client for ThreshCore's MCP endpoints.

This module intentionally has no method that confirms or executes a write. It
can discover tools, invoke catalogued read-only operations, and prepare a
proposal for a separate authenticated human-approval component.
"""
from __future__ import annotations

import json
import math
import os
import re
import ssl
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Mapping


_MAX_RESPONSE_BYTES = 4 * 1024 * 1024
_MAX_REQUEST_BYTES = 64 * 1024
_MAX_DEPTH = 8
_MAX_ARRAY_ITEMS = 32
_MAX_STRING_BYTES = 2048
_EXECUTABLE_KEYS = {"command", "script", "shell"}
_SECRET_VALUE = re.compile(
    r"(?i)(?:api[_-]?key|access[_-]?token|password|passwd|secret)\s*[:=]\s*\S+|"
    r"\bbearer\s+[A-Za-z0-9._~+/-]+=*"
)
_PRIVATE_KEYS = {
    "approvalticket",
    "capabilitytoken",
    "confirmtoken",
    "confirmationid",
    "sessionid",
}


class AdapterError(RuntimeError):
    """A safe, bounded adapter error that never includes request headers."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Do not forward session cookies or API keys through HTTP redirects."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


@dataclass(frozen=True)
class AdapterConfig:
    base_url: str
    timeout_seconds: float = 15.0
    api_key: str | None = field(default=None, repr=False)
    session_cookie: str | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        parsed = urllib.parse.urlsplit(self.base_url.rstrip("/"))
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise AdapterError("THRESHCORE_BASE_URL 必须是有效的 http/https 地址")
        if parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise AdapterError("THRESHCORE_BASE_URL 不得包含凭证、查询参数或片段")
        if not parsed.path.strip("/"):
            raise AdapterError("THRESHCORE_BASE_URL 必须包含 ThreshCore context-path")
        loopback = parsed.hostname.lower() in {"localhost", "127.0.0.1", "::1"}
        if parsed.scheme != "https" and not loopback:
            raise AdapterError("远程 ThreshCore 必须使用 HTTPS")
        if not 1 <= self.timeout_seconds <= 120:
            raise AdapterError("请求超时必须在 1 到 120 秒之间")

    @classmethod
    def from_env(cls) -> "AdapterConfig":
        base_url = os.environ.get("THRESHCORE_BASE_URL", "").strip().rstrip("/")
        if not base_url:
            raise AdapterError(
                "请设置 THRESHCORE_BASE_URL，并包含项目 context-path，例如 "
                "http://127.0.0.1:8088/award-log"
            )

        try:
            timeout = float(os.environ.get("THRESHCORE_TIMEOUT_SECONDS", "15"))
        except ValueError as exc:
            raise AdapterError("THRESHCORE_TIMEOUT_SECONDS 必须是数字") from exc
        if not 1 <= timeout <= 120:
            raise AdapterError("THRESHCORE_TIMEOUT_SECONDS 必须在 1 到 120 秒之间")

        return cls(
            base_url=base_url,
            timeout_seconds=timeout,
            api_key=os.environ.get("THRESHCORE_API_KEY") or None,
            session_cookie=os.environ.get("THRESHCORE_SESSION_COOKIE") or None,
        )


@dataclass(frozen=True)
class _ApprovalTicket:
    confirmation_id: str = field(repr=False)
    capability_token: str = field(repr=False)
    confirm_token: str = field(repr=False)
    session_id: str = field(default="", repr=False)
    preview_hash: str = field(default="", repr=False)
    expires_at_ms: int = 0


@dataclass(frozen=True)
class WriteProposal:
    """A human-review proposal with credentials kept out of its public view."""

    tool_name: str
    preview: Mapping[str, Any] = field(repr=False)
    expected_effect: Mapping[str, Any] = field(repr=False)
    recover: Mapping[str, Any] = field(repr=False)
    _ticket: _ApprovalTicket = field(repr=False)

    def public_view(self) -> dict[str, Any]:
        """Return only review material; never expose confirmation credentials."""
        return {
            "toolName": self.tool_name,
            "preview": _public_value(self.preview),
            "expectedEffect": _public_value(self.expected_effect),
            "recover": _public_value(self.recover),
            "expiresAtMs": self._ticket.expires_at_ms,
        }

    def approval_binding(self) -> dict[str, Any]:
        """Return non-secret identifiers for the authenticated approval UI."""
        return {
            "confirmationId": self._ticket.confirmation_id,
            "dryRunPreviewHash": self._ticket.preview_hash,
            "expiresAtMs": self._ticket.expires_at_ms,
        }


class ThreshCoreClient:
    """Allowlisted, bounded access to the ThreshCore MCP REST surface."""

    def __init__(self, config: AdapterConfig):
        self._config = config
        self._base_url = config.base_url.rstrip("/") + "/api/mcp"
        self._opener = urllib.request.build_opener(
            _NoRedirect,
            urllib.request.HTTPSHandler(context=ssl.create_default_context()),
        )

    @classmethod
    def from_env(cls) -> "ThreshCoreClient":
        return cls(AdapterConfig.from_env())

    def _request(self, method: str, path: str, payload: Mapping[str, Any] | None = None) -> dict[str, Any]:
        url = self._base_url + path
        headers = {"Accept": "application/json"}
        if self._config.api_key:
            headers["X-API-Key"] = self._config.api_key
        if self._config.session_cookie:
            headers["Cookie"] = self._config.session_cookie
            # Match SessionCsrfGuardFilter's trusted API-client contract.
            # The session still authenticates the user; this marker grants no
            # tool permission and never releases a write approval.
            headers["X-Requested-With"] = "XMLHttpRequest"

        data = None
        if payload is not None:
            encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            if len(encoded) > _MAX_REQUEST_BYTES:
                raise AdapterError("请求载荷超过 64 KiB 上限")
            data = encoded
            headers["Content-Type"] = "application/json; charset=utf-8"

        request = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with self._opener.open(request, timeout=self._config.timeout_seconds) as response:
                raw = response.read(_MAX_RESPONSE_BYTES + 1)
                if len(raw) > _MAX_RESPONSE_BYTES:
                    raise AdapterError("ThreshCore 响应超过 4 MiB 上限")
                status = response.status
        except urllib.error.HTTPError as exc:
            detail = exc.read(2048).decode("utf-8", errors="replace")
            raise AdapterError(f"ThreshCore HTTP {exc.code}: {detail[:1000]}") from None
        except urllib.error.URLError as exc:
            raise AdapterError(f"无法连接 ThreshCore：{exc.reason}") from None
        except TimeoutError:
            raise AdapterError("ThreshCore 请求超时") from None

        if status < 200 or status >= 300:
            raise AdapterError(f"ThreshCore 返回 HTTP {status}")
        try:
            result = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise AdapterError("ThreshCore 响应不是有效 JSON") from None
        if not isinstance(result, dict):
            raise AdapterError("ThreshCore 响应结构无效")
        return result

    def list_tools(self) -> list[dict[str, Any]]:
        response = self._request("GET", "/tools")
        tools = response.get("data")
        if response.get("success") is not True or not isinstance(tools, list):
            raise AdapterError("工具目录响应不符合 contractVersion 2")
        return [item for item in tools if isinstance(item, dict)]

    def invoke_read(
        self,
        tool_name: str,
        parameters: Mapping[str, Any],
        *,
        operation: str | None = None,
        user_message: str = "AIOS competition read-only observation",
    ) -> dict[str, Any]:
        self._validate_parameters(parameters)
        descriptor = self._descriptor(tool_name)
        self._validate_user_message(user_message)
        self._require_permission(descriptor, operation, parameters, "READ_ONLY")
        if descriptor.get("status") != "online":
            raise AdapterError(f"工具 {tool_name} 当前不可用")

        response = self._request(
            "POST",
            "/execute",
            {
                "toolName": tool_name,
                "parameters": dict(parameters),
                "userMessage": user_message,
                "previewOnly": False,
            },
        )
        if response.get("needConfirm") is True:
            raise AdapterError("只读调用意外进入审批阶段，已停止")
        if response.get("success") is not True:
            raise AdapterError(self._response_error(response))
        return _public_value(response)

    def propose_write(
        self,
        tool_name: str,
        parameters: Mapping[str, Any],
        *,
        operation: str | None = None,
        user_message: str = "AIOS competition proposed write; human approval required",
        session_id: str = "",
    ) -> WriteProposal:
        """Create a dry-run-backed proposal; this method never confirms it."""
        self._validate_parameters(parameters)
        descriptor = self._descriptor(tool_name)
        self._validate_user_message(user_message)
        self._require_permission(descriptor, operation, parameters, "WRITE_REQUESTED")
        if descriptor.get("status") != "online":
            raise AdapterError(f"工具 {tool_name} 当前不可用")

        response = self._request(
            "POST",
            "/propose",
            {
                "toolName": tool_name,
                "parameters": dict(parameters),
                "userMessage": user_message,
                "sessionId": session_id,
            },
        )
        if response.get("success") is not True or response.get("needConfirm") is not True:
            raise AdapterError(self._response_error(response))

        ticket = response.get("approvalTicket")
        preview = response.get("preview")
        if not isinstance(ticket, dict) or not isinstance(preview, dict):
            raise AdapterError("提案缺少审批凭证或预览，已停止")
        confirmation_id = _required_text(ticket, "confirmationId")
        capability_token = _required_text(ticket, "capabilityToken")
        confirm_token = _required_text(ticket, "confirmToken")
        preview_hash = _required_text(ticket, "dryRunPreviewHash")
        try:
            expires_at_ms = int(ticket.get("expiresAtMs"))
        except (TypeError, ValueError):
            raise AdapterError("提案有效期字段无效") from None

        return WriteProposal(
            tool_name=tool_name,
            preview=_public_value(preview),
            expected_effect=_mapping(response.get("expectedEffect")),
            recover=_mapping(response.get("recover")),
            _ticket=_ApprovalTicket(
                confirmation_id=confirmation_id,
                capability_token=capability_token,
                confirm_token=confirm_token,
                session_id=str(ticket.get("sessionId") or session_id),
                preview_hash=preview_hash,
                expires_at_ms=expires_at_ms,
            ),
        )

    def _descriptor(self, tool_name: str) -> dict[str, Any]:
        matches = [item for item in self.list_tools() if item.get("name") == tool_name]
        if len(matches) != 1:
            raise AdapterError(f"工具 {tool_name} 未唯一出现在 ThreshCore 工具目录")
        return matches[0]

    @staticmethod
    def _require_permission(
        descriptor: Mapping[str, Any],
        operation: str | None,
        parameters: Mapping[str, Any],
        expected: str,
    ) -> None:
        permissions = descriptor.get("operationPermissions")
        if not isinstance(permissions, dict):
            raise AdapterError("工具目录缺少 operationPermissions，按拒绝策略停止")
        supplied = [
            str(parameters[name]).strip()
            for name in ("operation", "op", "action")
            if parameters.get(name) is not None and str(parameters[name]).strip()
        ]
        if supplied and any(value != supplied[0] for value in supplied[1:]):
            raise AdapterError("operation/op/action 参数不一致，拒绝调用")
        actual = supplied[0] if supplied else None
        if operation and actual and operation != actual:
            raise AdapterError("权限检查的 operation 与实际参数不一致")
        if operation and not actual:
            raise AdapterError("混合工具必须在参数中明确给出受检 operation")
        key = actual or "default"
        if permissions.get(key) != expected:
            raise AdapterError(f"操作 {key} 权限不是 {expected}，按拒绝策略停止")

    @staticmethod
    def _validate_parameters(parameters: Mapping[str, Any]) -> None:
        if not isinstance(parameters, Mapping):
            raise AdapterError("parameters 必须是对象")

        def visit(value: Any, depth: int) -> None:
            if depth > _MAX_DEPTH:
                raise AdapterError("参数嵌套深度超过 8 层")
            if isinstance(value, Mapping):
                for key, item in value.items():
                    if not isinstance(key, str):
                        raise AdapterError("参数对象的键必须是字符串")
                    if key.strip().lower() in _EXECUTABLE_KEYS:
                        raise AdapterError(f"拒绝包含可执行参数键 {key}")
                    visit(item, depth + 1)
            elif isinstance(value, (list, tuple)):
                if len(value) > _MAX_ARRAY_ITEMS:
                    raise AdapterError("参数数组最多 32 项")
                for item in value:
                    visit(item, depth + 1)
            elif isinstance(value, str):
                if len(value.encode("utf-8")) > _MAX_STRING_BYTES:
                    raise AdapterError("单个字符串参数超过 2048 字节")
                if _SECRET_VALUE.search(value):
                    raise AdapterError("参数中疑似包含凭证，拒绝转发")
            elif value is not None and not isinstance(value, (bool, int, float)):
                raise AdapterError(f"不支持的参数类型：{type(value).__name__}")
            elif isinstance(value, float) and not math.isfinite(value):
                raise AdapterError("参数中不能包含 NaN 或无穷值")

        visit(parameters, 0)
        try:
            payload_size = len(json.dumps(parameters, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
        except (TypeError, ValueError):
            raise AdapterError("parameters 不能序列化为 JSON") from None
        if payload_size > _MAX_REQUEST_BYTES:
            raise AdapterError("参数整体超过 64 KiB")

    @staticmethod
    def _validate_user_message(value: str) -> None:
        if not isinstance(value, str) or len(value.encode("utf-8")) > 4096:
            raise AdapterError("userMessage 必须是 4096 字节以内的文本")
        if _SECRET_VALUE.search(value):
            raise AdapterError("userMessage 疑似包含凭证，拒绝转发")

    @staticmethod
    def _response_error(response: Mapping[str, Any]) -> str:
        code = response.get("securityCode") or response.get("statusCode") or "REQUEST_REJECTED"
        message = str(response.get("error") or response.get("message") or "请求未成功")[:500]
        return f"ThreshCore 拒绝请求 [{code}]: {message}"


def _required_text(mapping: Mapping[str, Any], key: str) -> str:
    value = mapping.get(key)
    if not isinstance(value, str) or not value.strip():
        raise AdapterError(f"提案字段 {key} 缺失")
    return value


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _public_value(value: Any) -> Any:
    """Recursively remove approval credentials before model-visible output."""
    if isinstance(value, Mapping):
        return {
            str(key): _public_value(item)
            for key, item in value.items()
            if str(key).replace("_", "").lower() not in _PRIVATE_KEYS
        }
    if isinstance(value, list):
        return [_public_value(item) for item in value]
    if isinstance(value, tuple):
        return [_public_value(item) for item in value]
    return value
