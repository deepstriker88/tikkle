#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""tikkle-mcp — tikkle(티끌모아) 공개 데이터 읽기 전용 MCP 서버.

· 전송: stdio (MCP stdio 규격) — 줄바꿈 구분 JSON(JSON-RPC 2.0) 기본, Content-Length 프레이밍도 수용
· 프로토콜: JSON-RPC 2.0 — initialize / ping / tools/list / tools/call, notifications/* 무응답
· 도구 4개(읽기 전용):
    search_events(query, channel, max_days_left, free_only, limit)
    get_closing_soon(days, channel, limit)
    get_high_value(min_prize_hint, limit)
    get_competition_radar(limit)
· 개인정보 0 · 쓰기 0 · 외부 호출은 고정 공개 URL(https://deepstriker88.github.io/tikkle/data/*.json)만.
  로컬 data/*.json 이 있으면(auto, 기본) 로컬을 읽고, 없을 때만 원격 공개 JSON을 읽는다.
  --source remote 는 원격 우선, 실패 시 로컬 JSON으로 오프라인 폴백.
· 표준 라이브러리만 사용(의존성 0). Python 3.9+.

실행:
  python3 mcp/tikkle_mcp.py                      # auto: 로컬 data/ 있으면 로컬, 없으면 원격
  python3 mcp/tikkle_mcp.py --source local --data-dir ./data
  python3 mcp/tikkle_mcp.py --source remote      # 원격 우선 + 로컬 폴백
  python3 mcp/tikkle_mcp.py --version
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

SERVER_NAME = "tikkle-mcp"
SERVER_VERSION = "1.0.0"
API_VERSION = "1"
DEFAULT_PUBLIC_BASE_URL = "https://deepstriker88.github.io/tikkle/"
ROOT_DIR = Path(__file__).resolve().parents[1]
DEFAULT_DATA_DIR = ROOT_DIR / "data"

# 고정 파일 매핑 — 도구 인자로 파일 경로·URL을 받지 않는다(경로 탐색·SSRF 차단).
DATA_FILES = {
    "events": "data/events.json",
    "radar": "data/radar.json",
    "meta": "data/meta.json",
}
ALLOWED_REMOTE_HOST = "deepstriker88.github.io"
FETCH_TIMEOUT_S = 8.0
MAX_REMOTE_BYTES = 16 * 1024 * 1024
MAX_MESSAGE_BYTES = 4 * 1024 * 1024
CACHE_TTL_S = 300.0

CHANNELS = ("instagram", "youtube", "blog", "survey")
CHANNEL_VALUES = ("all",) + CHANNELS
MAX_LIMIT = 50
DEFAULT_LIMIT = 20
MAX_QUERY_LEN = 200
MAX_DAYS = 365
MAX_PRIZE_HINT = 1_000_000_000

SUPPORTED_PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
LATEST_PROTOCOL_VERSION = SUPPORTED_PROTOCOL_VERSIONS[0]
KST = ZoneInfo("Asia/Seoul")

# JSON-RPC 2.0 에러 코드
PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603

DEBUG = os.environ.get("TIKKLE_MCP_DEBUG") == "1"


def _log(message: str) -> None:
    """진단 로그는 반드시 stderr 로만 보낸다(stdout 은 JSON-RPC 전용)."""
    if DEBUG:
        print(f"[{SERVER_NAME}] {message}", file=sys.stderr, flush=True)


class RpcError(Exception):
    def __init__(self, code: int, message: str, data: Any = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = data


class ToolInputError(ValueError):
    """도구 인자가 스키마와 맞지 않을 때 → JSON-RPC -32602."""


class DataUnavailableError(RuntimeError):
    """데이터를 로컬·원격 어디서도 읽지 못했을 때 → 도구 결과 isError."""


# ───────────────────────────── 데이터 로더 ─────────────────────────────


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    """리다이렉트도 허용 호스트(https://deepstriker88.github.io) 안에서만 따라간다."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
        parsed = urllib.parse.urlparse(newurl)
        if parsed.scheme != "https" or parsed.hostname != ALLOWED_REMOTE_HOST:
            raise urllib.error.HTTPError(newurl, code, "redirect to disallowed host", headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_OPENER = urllib.request.build_opener(_SafeRedirectHandler())


class DataStore:
    """고정 데이터 파일 3종을 읽기 전용으로 제공한다(디스크 쓰기 없음)."""

    def __init__(self, data_dir: Path | str, source: str = "auto"):
        if source not in ("auto", "local", "remote"):
            raise ValueError(f"invalid source: {source}")
        self.data_dir = Path(data_dir)
        self.source = source
        self._cache: dict[str, tuple[Any, str, float]] = {}

    # 로컬 경로는 고정 파일명만 사용한다.
    def _local_path(self, name: str) -> Path:
        rel = DATA_FILES.get(name)
        if rel is None:
            raise KeyError(name)
        return self.data_dir / Path(rel).name

    @staticmethod
    def remote_url(name: str) -> str:
        rel = DATA_FILES[name]
        url = urllib.parse.urljoin(DEFAULT_PUBLIC_BASE_URL, rel)
        parsed = urllib.parse.urlparse(url)
        if parsed.scheme != "https" or parsed.hostname != ALLOWED_REMOTE_HOST:
            raise DataUnavailableError("원격 URL 허용 목록 위반")  # 상수라 도달하지 않아야 한다
        return url

    def _read_local(self, name: str) -> Any:
        path = self._local_path(name)
        if not path.is_file():
            raise FileNotFoundError(str(path))
        return json.loads(path.read_text(encoding="utf-8"))

    def _fetch_remote(self, name: str) -> Any:
        url = self.remote_url(name)
        req = urllib.request.Request(
            url,
            headers={"User-Agent": f"{SERVER_NAME}/{SERVER_VERSION}", "Accept": "application/json"},
            method="GET",
        )
        try:
            with _OPENER.open(req, timeout=FETCH_TIMEOUT_S) as resp:  # noqa: S310 (고정 https URL + 호스트 제한 리다이렉트)
                status = getattr(resp, "status", 200)
                final = urllib.parse.urlparse(resp.geturl())
                if final.scheme != "https" or final.hostname != ALLOWED_REMOTE_HOST:
                    raise DataUnavailableError("원격 리다이렉트가 허용 호스트를 벗어났습니다")
                if status != 200:
                    raise DataUnavailableError(f"원격 응답 HTTP {status}")
                raw = resp.read(MAX_REMOTE_BYTES + 1)
        except DataUnavailableError:
            raise
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            raise DataUnavailableError(f"원격 데이터 요청 실패: {exc}") from exc
        if len(raw) > MAX_REMOTE_BYTES:
            raise DataUnavailableError("원격 데이터 크기 상한 초과")
        try:
            return json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise DataUnavailableError(f"원격 JSON 파싱 실패: {exc}") from exc

    def get(self, name: str) -> tuple[Any, str]:
        """(문서, 출처) 반환. 출처: local | remote | local_fallback"""
        if name not in DATA_FILES:
            raise KeyError(name)
        now = time.monotonic()
        cached = self._cache.get(name)
        if cached is not None:
            # 로컬 파일은 프로세스 동안 캐시, 원격·폴백은 TTL 동안만 캐시(복구 시 재시도).
            if cached[1] == "local" or now - cached[2] < CACHE_TTL_S:
                return cached[0], cached[1]

        origin: str
        try:
            if self.source == "local":
                doc, origin = self._read_local(name), "local"
            elif self.source == "remote":
                try:
                    doc, origin = self._fetch_remote(name), "remote"
                except DataUnavailableError as remote_exc:
                    try:
                        doc, origin = self._read_local(name), "local_fallback"
                        _log(f"remote failed ({remote_exc}); using local fallback for {name}")
                    except (OSError, ValueError) as local_exc:
                        raise DataUnavailableError(
                            f"원격·로컬 모두 실패: {remote_exc} / {local_exc}") from local_exc
            else:  # auto
                try:
                    doc, origin = self._read_local(name), "local"
                except (OSError, ValueError):
                    doc, origin = self._fetch_remote(name), "remote"
        except FileNotFoundError as exc:
            raise DataUnavailableError(f"로컬 데이터 파일이 없습니다: {Path(exc.args[0]).name}") from exc
        except json.JSONDecodeError as exc:
            raise DataUnavailableError(f"로컬 JSON 파싱 실패: {exc}") from exc

        self._cache[name] = (doc, origin, now)
        return doc, origin


# ───────────────────────────── 인자 검증 ─────────────────────────────


def _check_unknown_args(args: dict, allowed: tuple[str, ...]) -> None:
    unknown = sorted(set(args) - set(allowed))
    if unknown:
        raise ToolInputError(f"허용되지 않은 인자: {', '.join(unknown)} (허용: {', '.join(allowed)})")


def _arg_int(args: dict, key: str, default: int, lo: int, hi: int) -> int:
    if key not in args or args[key] is None:
        return default
    value = args[key]
    if isinstance(value, bool) or not isinstance(value, int):
        raise ToolInputError(f"'{key}'는 정수여야 합니다")
    if value < lo or value > hi:
        raise ToolInputError(f"'{key}'는 {lo}~{hi} 범위여야 합니다 (받은 값: {value})")
    return value


def _arg_bool(args: dict, key: str, default: bool) -> bool:
    if key not in args or args[key] is None:
        return default
    value = args[key]
    if not isinstance(value, bool):
        raise ToolInputError(f"'{key}'는 true/false여야 합니다")
    return value


def _arg_channel(args: dict, key: str = "channel") -> str:
    if key not in args or args[key] is None:
        return "all"
    value = args[key]
    if not isinstance(value, str):
        raise ToolInputError(f"'{key}'는 문자열이어야 합니다")
    value = value.strip().lower()
    if value not in CHANNEL_VALUES:
        raise ToolInputError(f"'{key}'는 {', '.join(CHANNEL_VALUES)} 중 하나여야 합니다")
    return value


def _arg_query(args: dict, key: str = "query") -> list[str]:
    if key not in args or args[key] is None:
        return []
    value = args[key]
    if not isinstance(value, str):
        raise ToolInputError(f"'{key}'는 문자열이어야 합니다")
    value = value.strip()
    if len(value) > MAX_QUERY_LEN:
        raise ToolInputError(f"'{key}'는 {MAX_QUERY_LEN}자 이하여야 합니다")
    if not value:
        return []
    tokens = value.casefold().split()
    if len(tokens) > 8:
        raise ToolInputError("검색어는 공백 기준 8개 단어 이하여야 합니다")
    return tokens


# ───────────────────────────── 도구 구현 ─────────────────────────────

_PRIZE_UNIT = {"억": 100_000_000, "만": 10_000, "천": 1_000, None: 1}
_PRIZE_RE = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*(억|만|천)?\s*원")


def estimate_prize_krw(prize: Any) -> int:
    """경품 문구에서 가장 큰 원화 금액을 추정한다(휴리스틱, 공식 가액 아님)."""
    if not isinstance(prize, str) or not prize:
        return 0
    best = 0
    for match in _PRIZE_RE.finditer(prize):
        try:
            number = float(match.group(1).replace(",", ""))
        except ValueError:
            continue
        value = int(number * _PRIZE_UNIT[match.group(2)])
        if value > best:
            best = value
    return best


def _generated_at(store: DataStore) -> str | None:
    try:
        meta, _ = store.get("meta")
        if isinstance(meta, dict) and isinstance(meta.get("generated_at"), str):
            return meta["generated_at"]
    except DataUnavailableError:
        pass
    return None


def _envelope(store: DataStore, origin: str, items: list, total_matched: int, limit: int, **extra: Any) -> dict:
    out: dict[str, Any] = {
        "api_version": API_VERSION,
        "data_source": origin,
        "generated_at": _generated_at(store),
        "count": len(items),
        "total_matched": total_matched,
        "limit": limit,
        "items": items,
    }
    out.update(extra)
    return out


def _now_kst() -> datetime:
    """현재 시각(KST). 테스트에서는 이 함수를 바꿔 날짜 경계를 고정한다."""
    return datetime.now(KST)


def _kst_date(now: datetime | None = None) -> date:
    """now 의 KST 날짜(naive 값은 KST 로 간주)."""
    now = now or _now_kst()
    if now.tzinfo is None:
        now = now.replace(tzinfo=KST)
    return now.astimezone(KST).date()


def _remaining_days(event: dict, now: datetime | None = None) -> int | None:
    """마감까지 남은 일수 — deadline 과 현재 KST 날짜의 차이로 직접 계산한다.

    스냅샷의 d_day 는 생성 시각 기준이라 날짜가 바뀌면 하루 밀린다. deadline 이 없거나
    해석할 수 없을 때만 스냅샷 d_day 로 폴백한다.
    """
    today = _kst_date(now)
    deadline = event.get("deadline")
    if isinstance(deadline, str) and deadline.strip():
        try:
            return (date.fromisoformat(deadline.strip()[:10]) - today).days
        except ValueError:
            pass
    d_day = event.get("d_day")
    if isinstance(d_day, int) and not isinstance(d_day, bool):
        return d_day
    return None


def _in_days(event: dict, max_days: int, now: datetime | None = None) -> bool:
    d_day = _remaining_days(event, now)
    return d_day is not None and 0 <= d_day <= max_days


def _with_current_d_day(event: dict, now: datetime | None = None) -> dict:
    """응답 항목의 d_day 를 현재 KST 날짜 기준 값으로 맞춘다(스키마 하한 -1)."""
    d_day = _remaining_days(event, now)
    if d_day is None:
        return event
    d_day = max(d_day, -1)
    if d_day == event.get("d_day"):
        return event
    item = dict(event)
    item["d_day"] = d_day
    return item


def tool_search_events(store: DataStore, args: dict) -> dict:
    _check_unknown_args(args, ("query", "channel", "max_days_left", "free_only", "limit"))
    tokens = _arg_query(args)
    channel = _arg_channel(args)
    max_days_left = _arg_int(args, "max_days_left", -1, 0, MAX_DAYS)
    if "max_days_left" in args and args["max_days_left"] is None:
        max_days_left = -1
    free_only = _arg_bool(args, "free_only", False)
    limit = _arg_int(args, "limit", DEFAULT_LIMIT, 1, MAX_LIMIT)
    now = _now_kst()

    events, origin = store.get("events")
    if not isinstance(events, list):
        raise DataUnavailableError("events.json 형식이 배열이 아닙니다")

    matched: list[dict] = []
    for event in events:
        if not isinstance(event, dict):
            continue
        if channel != "all" and event.get("platform") != channel:
            continue
        if max_days_left >= 0 and not _in_days(event, max_days_left, now):
            continue
        if free_only and event.get("requires_fee") is not False:
            continue
        if tokens:
            haystack = " ".join(
                str(event.get(k) or "") for k in ("title", "agency", "prize", "method_summary")
            ).casefold()
            if not all(tok in haystack for tok in tokens):
                continue
        matched.append(_with_current_d_day(event, now))

    return _envelope(store, origin, matched[:limit], len(matched), limit)


def tool_get_closing_soon(store: DataStore, args: dict) -> dict:
    _check_unknown_args(args, ("days", "channel", "limit"))
    days = _arg_int(args, "days", 3, 0, 30)
    channel = _arg_channel(args)
    limit = _arg_int(args, "limit", DEFAULT_LIMIT, 1, MAX_LIMIT)
    now = _now_kst()

    events, origin = store.get("events")
    if not isinstance(events, list):
        raise DataUnavailableError("events.json 형식이 배열이 아닙니다")

    matched = [
        _with_current_d_day(e, now) for e in events
        if isinstance(e, dict) and _in_days(e, days, now) and (channel == "all" or e.get("platform") == channel)
    ]
    return _envelope(store, origin, matched[:limit], len(matched), limit, days=days, channel=channel)


def tool_get_high_value(store: DataStore, args: dict) -> dict:
    _check_unknown_args(args, ("min_prize_hint", "limit"))
    min_hint = _arg_int(args, "min_prize_hint", 50_000, 0, MAX_PRIZE_HINT)
    limit = _arg_int(args, "limit", DEFAULT_LIMIT, 1, MAX_LIMIT)

    events, origin = store.get("events")
    if not isinstance(events, list):
        raise DataUnavailableError("events.json 형식이 배열이 아닙니다")

    scored: list[tuple[int, int, str, dict]] = []
    for event in events:
        if not isinstance(event, dict):
            continue
        estimate = estimate_prize_krw(event.get("prize"))
        flagged = event.get("is_over_50k") is True
        # 공식 5만원 초과 플래그가 있으면 최소 50,001원으로 올려 잡는다.
        effective = max(estimate, 50_001 if flagged else 0)
        if effective <= 0 or effective < min_hint:
            continue
        item = dict(event)
        item["prize_estimate_krw"] = effective
        item["prize_estimate_basis"] = "is_over_50k" if flagged else "prize_text"
        d_day = event.get("d_day")
        sort_d = d_day if isinstance(d_day, int) and not isinstance(d_day, bool) else 10_000
        scored.append((-effective, sort_d, str(event.get("id") or ""), item))

    scored.sort(key=lambda t: (t[0], t[1], t[2]))
    items = [t[3] for t in scored[:limit]]
    return _envelope(
        store, origin, items, len(scored), limit,
        min_prize_hint=min_hint,
        note="prize_estimate_krw는 경품 문구·5만원 초과 플래그로 계산한 추정치입니다. 실제 가액·조건은 official_url 원문에서 확인하세요.",
    )


def tool_get_competition_radar(store: DataStore, args: dict) -> dict:
    _check_unknown_args(args, ("limit",))
    limit = _arg_int(args, "limit", DEFAULT_LIMIT, 1, MAX_LIMIT)

    radar, origin = store.get("radar")
    if not isinstance(radar, dict) or not isinstance(radar.get("items"), list):
        raise DataUnavailableError("radar.json 형식이 올바르지 않습니다")

    all_items = radar["items"]
    return _envelope(
        store, origin, all_items[:limit], len(all_items), limit,
        radar_generated_at=radar.get("generated_at"),
        criteria=radar.get("criteria"),
    )


TOOL_DEFS: list[dict] = [
    {
        "name": "search_events",
        "title": "tikkle 이벤트 검색",
        "description": (
            "tikkle(티끌모아) 공개 경품·이벤트에서 키워드·매체·마감일·무료 여부로 검색합니다. "
            "결과는 마감 임박순이며 official_url로 공식 원문을 확인하세요."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "제목·기관·경품·참여방법 안에서 찾을 단어(공백으로 여러 단어 AND)", "maxLength": MAX_QUERY_LEN},
                "channel": {"type": "string", "enum": list(CHANNEL_VALUES), "default": "all", "description": "매체 필터"},
                "max_days_left": {"type": "integer", "minimum": 0, "maximum": MAX_DAYS, "description": "마감까지 남은 일수 상한(D-0~D-N). 예: 3"},
                "free_only": {"type": "boolean", "default": False, "description": "true면 참여 비용이 있는 이벤트를 제외"},
                "limit": {"type": "integer", "minimum": 1, "maximum": MAX_LIMIT, "default": DEFAULT_LIMIT, "description": "최대 반환 건수"},
            },
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True},
    },
    {
        "name": "get_closing_soon",
        "title": "마감 임박 이벤트",
        "description": "지금부터 days일 안에 마감하는 tikkle 이벤트를 마감 임박순으로 돌려줍니다(기본 D-0~D-3).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "days": {"type": "integer", "minimum": 0, "maximum": 30, "default": 3, "description": "오늘부터 몇 일 안 마감까지(0=오늘 마감)"},
                "channel": {"type": "string", "enum": list(CHANNEL_VALUES), "default": "all", "description": "매체 필터"},
                "limit": {"type": "integer", "minimum": 1, "maximum": MAX_LIMIT, "default": DEFAULT_LIMIT, "description": "최대 반환 건수"},
            },
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True},
    },
    {
        "name": "get_high_value",
        "title": "고가 경품 이벤트",
        "description": (
            "경품 가액이 큰 이벤트를 추정 가액순으로 돌려줍니다. is_over_50k(5만원 초과 플래그)와 "
            "경품 문구의 금액 추정치(만원·천원·원)를 함께 씁니다. 추정치는 어디까지나 힌트입니다."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "min_prize_hint": {"type": "integer", "minimum": 0, "maximum": MAX_PRIZE_HINT, "default": 50000, "description": "이 금액(원) 이상으로 추정되는 이벤트만"},
                "limit": {"type": "integer", "minimum": 1, "maximum": MAX_LIMIT, "default": DEFAULT_LIMIT, "description": "최대 반환 건수"},
            },
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True},
    },
    {
        "name": "get_competition_radar",
        "title": "0토큰 레이더",
        "description": (
            "tikkle 0토큰 레이더(D-0~D-1 · 로그인 불필요 · 무료 · 기프티콘/IT 태그) 항목을 돌려줍니다. "
            "관측 경쟁률(competition, participants)이 있으면 함께 실립니다."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "minimum": 1, "maximum": MAX_LIMIT, "default": DEFAULT_LIMIT, "description": "최대 반환 건수"},
            },
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True},
    },
]

TOOL_HANDLERS = {
    "search_events": tool_search_events,
    "get_closing_soon": tool_get_closing_soon,
    "get_high_value": tool_get_high_value,
    "get_competition_radar": tool_get_competition_radar,
}

SERVER_INSTRUCTIONS = (
    "tikkle(티끌모아)는 한국 공식 경품·이벤트를 모아 둔 무료 공개 피드입니다. "
    "이 서버는 읽기 전용 도구 4개만 제공합니다: search_events, get_closing_soon, get_high_value, get_competition_radar. "
    "응모·제출·결제는 하지 않으며, 응모 조건과 기간은 각 항목의 official_url 원문에서 확인해야 합니다."
)


# ───────────────────────────── MCP 서버 ─────────────────────────────


class TikkleMcpServer:
    def __init__(self, store: DataStore):
        self.store = store

    # JSON-RPC 응답 헬퍼
    @staticmethod
    def _result(msg_id: Any, result: Any) -> dict:
        return {"jsonrpc": "2.0", "id": msg_id, "result": result}

    @staticmethod
    def _error(msg_id: Any, code: int, message: str, data: Any = None) -> dict:
        err: dict[str, Any] = {"code": code, "message": message}
        if data is not None:
            err["data"] = data
        return {"jsonrpc": "2.0", "id": msg_id, "error": err}

    def handle_initialize(self, params: dict) -> dict:
        requested = params.get("protocolVersion")
        version = requested if requested in SUPPORTED_PROTOCOL_VERSIONS else LATEST_PROTOCOL_VERSION
        return {
            "protocolVersion": version,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": SERVER_NAME, "title": "tikkle MCP (티끌모아)", "version": SERVER_VERSION},
            "instructions": SERVER_INSTRUCTIONS,
        }

    def handle_tools_list(self) -> dict:
        return {"tools": TOOL_DEFS}

    def handle_tools_call(self, params: dict) -> dict:
        if not isinstance(params, dict):
            raise RpcError(INVALID_PARAMS, "tools/call params는 객체여야 합니다")
        name = params.get("name")
        if not isinstance(name, str) or name not in TOOL_HANDLERS:
            raise RpcError(INVALID_PARAMS, f"알 수 없는 도구입니다: {name!r} (사용 가능: {', '.join(TOOL_HANDLERS)})")
        arguments = params.get("arguments")
        if arguments is None:
            arguments = {}
        if not isinstance(arguments, dict):
            raise RpcError(INVALID_PARAMS, "arguments는 객체여야 합니다")
        try:
            payload = TOOL_HANDLERS[name](self.store, arguments)
        except ToolInputError as exc:
            raise RpcError(INVALID_PARAMS, f"잘못된 인자: {exc}") from exc
        except DataUnavailableError as exc:
            return {
                "content": [{"type": "text", "text": f"데이터를 불러올 수 없습니다: {exc}"}],
                "isError": True,
            }
        except Exception as exc:  # noqa: BLE001 — 도구 실행 오류는 isError 결과로 돌려준다
            _log(f"tool {name} failed: {exc!r}")
            return {
                "content": [{"type": "text", "text": f"도구 실행 오류: {type(exc).__name__}"}],
                "isError": True,
            }
        text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        return {
            "content": [{"type": "text", "text": text}],
            "structuredContent": payload,
            "isError": False,
        }

    def handle_single(self, msg: Any) -> dict | None:
        if not isinstance(msg, dict):
            return self._error(None, INVALID_REQUEST, "Invalid Request")
        msg_id = msg.get("id")
        is_notification = "id" not in msg
        method = msg.get("method")
        if msg.get("jsonrpc") != "2.0" or not isinstance(method, str):
            return None if is_notification else self._error(msg_id, INVALID_REQUEST, "Invalid Request")
        params = msg.get("params")
        if params is None:
            params = {}

        # 알림은 응답하지 않는다.
        if is_notification or method.startswith("notifications/"):
            return None

        try:
            if method == "initialize":
                if not isinstance(params, dict):
                    raise RpcError(INVALID_PARAMS, "initialize params는 객체여야 합니다")
                return self._result(msg_id, self.handle_initialize(params))
            if method == "ping":
                return self._result(msg_id, {})
            if method == "tools/list":
                return self._result(msg_id, self.handle_tools_list())
            if method == "tools/call":
                return self._result(msg_id, self.handle_tools_call(params))
            raise RpcError(METHOD_NOT_FOUND, f"Method not found: {method}")
        except RpcError as exc:
            return self._error(msg_id, exc.code, exc.message, exc.data)
        except Exception as exc:  # noqa: BLE001
            _log(f"internal error: {exc!r}")
            return self._error(msg_id, INTERNAL_ERROR, "Internal error")

    def handle_payload(self, payload: Any) -> Any:
        """단일 메시지 또는 batch 배열을 처리한다. 응답할 것이 없으면 None."""
        if isinstance(payload, list):
            if not payload:
                return self._error(None, INVALID_REQUEST, "Invalid Request")
            responses = [r for r in (self.handle_single(m) for m in payload) if r is not None]
            return responses or None
        return self.handle_single(payload)


class FramingError(Exception):
    pass


class StdioChannel:
    """stdio 입출력 — 줄바꿈 JSON 기본, Content-Length 프레이밍도 읽고 같은 방식으로 응답."""

    def __init__(self, inp, out):
        self.inp = inp  # binary
        self.out = out  # binary

    def read(self) -> tuple[str | None, str]:
        while True:
            line = self.inp.readline()
            if not line:
                return None, "jsonl"
            if line in (b"\n", b"\r\n"):
                continue
            break
        if line.lower().startswith(b"content-length:"):
            headers: dict[str, str] = {}
            while line not in (b"\n", b"\r\n"):
                key, _, value = line.decode("latin1").partition(":")
                headers[key.strip().lower()] = value.strip()
                line = self.inp.readline()
                if not line:
                    return None, "lsp"
            try:
                length = int(headers.get("content-length", ""))
            except ValueError as exc:
                raise FramingError("invalid Content-Length") from exc
            if length < 0 or length > MAX_MESSAGE_BYTES:
                raise FramingError("Content-Length out of range")
            body = self.inp.read(length)
            if body is None or len(body) != length:
                return None, "lsp"
            return body.decode("utf-8", errors="replace"), "lsp"
        if len(line) > MAX_MESSAGE_BYTES:
            raise FramingError("message too large")
        return line.decode("utf-8", errors="replace"), "jsonl"

    def write(self, payload: Any, framing: str = "jsonl") -> None:
        data = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        if framing == "lsp":
            self.out.write(f"Content-Length: {len(data)}\r\n\r\n".encode("ascii") + data)
        else:
            self.out.write(data + b"\n")
        self.out.flush()


def serve(server: TikkleMcpServer, channel: StdioChannel) -> int:
    while True:
        try:
            raw, framing = channel.read()
        except FramingError as exc:
            channel.write(server._error(None, PARSE_ERROR, f"Parse error: {exc}"), "jsonl")
            continue
        if raw is None:
            return 0
        if not raw.strip():
            continue
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError as exc:
            channel.write(server._error(None, PARSE_ERROR, f"Parse error: {exc.lineno}:{exc.colno}"), framing)
            continue
        response = server.handle_payload(payload)
        if response is not None:
            channel.write(response, framing)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="tikkle(티끌모아) 공개 데이터 읽기 전용 MCP 서버 (stdio, JSON-RPC 2.0)")
    parser.add_argument("--data-dir", default=str(DEFAULT_DATA_DIR), help="로컬 data/*.json 디렉터리 (기본: 저장소 data/)")
    parser.add_argument("--source", choices=("auto", "local", "remote"), default="auto",
                        help="auto(기본): 로컬 있으면 로컬, 없으면 원격 / local / remote(실패 시 로컬 폴백)")
    parser.add_argument("--version", action="store_true", help="버전 출력 후 종료")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.version:
        print(f"{SERVER_NAME} {SERVER_VERSION} (api v{API_VERSION})")
        return 0
    store = DataStore(args.data_dir, source=args.source)
    server = TikkleMcpServer(store)
    channel = StdioChannel(sys.stdin.buffer, sys.stdout.buffer)
    try:
        return serve(server, channel)
    except KeyboardInterrupt:
        return 0
    except BrokenPipeError:
        return 0


if __name__ == "__main__":
    sys.exit(main())
