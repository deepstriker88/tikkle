#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""tikkle-mcp 회귀 테스트 (표준 라이브러리 unittest, 네트워크 0).

실행:
  python3 mcp/test_tikkle_mcp.py -v
검증 항목:
  · JSON-RPC 2.0 / MCP stdio 왕복: initialize → notifications/initialized → ping → tools/list → tools/call 4종
  · Content-Length(LSP) 프레이밍 · batch · 잘못된 JSON/요청/메서드/인자 에러 코드
  · 도구 결과가 data/*.json 실제 값과 일치하는지(필터·정렬·상한)
  · 오프라인 폴백(remote 실패 → local) · 고정 URL · 경로 탐색 차단 · 데이터 없음 isError
"""
from __future__ import annotations

import json
import queue
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from datetime import date, datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
SERVER = HERE / "tikkle_mcp.py"
DATA_DIR = HERE.parent / "data"
sys.path.insert(0, str(HERE))

import tikkle_mcp as tm  # noqa: E402


def load(name: str):
    return json.loads((DATA_DIR / name).read_text(encoding="utf-8"))


class McpClient:
    """stdio JSON-RPC 클라이언트 — 줄바꿈 JSON / Content-Length 둘 다 지원."""

    def __init__(self, extra_args: list[str] | None = None, source: str = "local", data_dir: str | None = None,
                 threaded: bool = True):
        args = [sys.executable, str(SERVER), "--source", source, "--data-dir", str(data_dir or DATA_DIR)]
        args.extend(extra_args or [])
        self.proc = subprocess.Popen(
            args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            cwd=str(HERE.parent),
        )
        self._q: queue.Queue[bytes] = queue.Queue()
        self._threaded = threaded
        if threaded:
            self._reader = threading.Thread(target=self._read_loop, daemon=True)
            self._reader.start()
        self._next_id = 0

    def _read_loop(self) -> None:
        assert self.proc.stdout is not None
        try:
            while True:
                line = self.proc.stdout.readline()
                if not line:
                    break
                self._q.put(line)
        except Exception:  # noqa: BLE001
            pass

    def send_line(self, text: str) -> None:
        assert self.proc.stdin is not None
        self.proc.stdin.write(text.encode("utf-8") + b"\n")
        self.proc.stdin.flush()

    def send_obj(self, obj) -> None:
        self.send_line(json.dumps(obj, ensure_ascii=False))

    def read_line(self, timeout: float = 15.0) -> bytes:
        if not self._threaded:
            assert self.proc.stdout is not None
            return self.proc.stdout.readline()
        try:
            return self._q.get(timeout=timeout)
        except queue.Empty as exc:
            raise AssertionError(f"no response within {timeout}s; stderr={self.stderr_tail()}") from exc

    def read_json(self, timeout: float = 15.0):
        return json.loads(self.read_line(timeout).decode("utf-8"))

    def expect_silence(self, wait: float = 0.3) -> None:
        try:
            leftover = self._q.get(timeout=wait)
            raise AssertionError(f"unexpected response: {leftover[:200]!r}")
        except queue.Empty:
            return

    def request(self, method: str, params=None):
        self._next_id += 1
        msg = {"jsonrpc": "2.0", "id": self._next_id, "method": method}
        if params is not None:
            msg["params"] = params
        self.send_obj(msg)
        resp = self.read_json()
        assert resp.get("id") == self._next_id, f"id mismatch: {resp}"
        return resp

    def notify(self, method: str, params=None) -> None:
        msg = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        self.send_obj(msg)

    def call_tool(self, name: str, arguments=None):
        params = {"name": name}
        if arguments is not None:
            params["arguments"] = arguments
        return self.request("tools/call", params)

    def stderr_tail(self) -> str:
        try:
            self.proc.stderr.flush()
        except Exception:  # noqa: BLE001
            pass
        return ""

    def close(self) -> None:
        try:
            if self.proc.stdin:
                self.proc.stdin.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait(timeout=5)
        for stream in (self.proc.stdout, self.proc.stderr):
            try:
                if stream:
                    stream.close()
            except Exception:  # noqa: BLE001
                pass


class ProtocolTests(unittest.TestCase):
    def setUp(self) -> None:
        self.client = McpClient()

    def tearDown(self) -> None:
        self.client.close()

    def test_01_initialize_and_session_flow(self) -> None:
        resp = self.client.request("initialize", {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "unittest", "version": "1.0"},
        })
        self.assertNotIn("error", resp)
        result = resp["result"]
        self.assertEqual(result["protocolVersion"], "2025-06-18")
        self.assertEqual(result["serverInfo"]["name"], "tikkle-mcp")
        self.assertIn("tools", result["capabilities"])
        self.assertIn("instructions", result)

        # notifications/initialized 는 응답이 없어야 한다 → 다음 요청 응답이 곧바로 ping 결과인지 확인
        self.client.notify("notifications/initialized")
        ping = self.client.request("ping")
        self.assertEqual(ping["result"], {})
        self.client.expect_silence()

    def test_02_initialize_unknown_version_negotiates_latest(self) -> None:
        resp = self.client.request("initialize", {"protocolVersion": "1999-01-01", "capabilities": {}})
        self.assertEqual(resp["result"]["protocolVersion"], tm.LATEST_PROTOCOL_VERSION)

    def test_03_tools_list(self) -> None:
        resp = self.client.request("tools/list")
        tools = resp["result"]["tools"]
        names = [t["name"] for t in tools]
        self.assertEqual(names, ["search_events", "get_closing_soon", "get_high_value", "get_competition_radar"])
        for tool in tools:
            self.assertEqual(tool["inputSchema"]["type"], "object")
            self.assertIs(tool["inputSchema"].get("additionalProperties"), False)
            self.assertTrue(tool["annotations"]["readOnlyHint"])
            self.assertTrue(tool["description"])
        # 시그니처 인자 이름이 브리프와 정확히 같은지
        by_name = {t["name"]: set(t["inputSchema"]["properties"]) for t in tools}
        self.assertEqual(by_name["search_events"], {"query", "channel", "max_days_left", "free_only", "limit"})
        self.assertEqual(by_name["get_closing_soon"], {"days", "channel", "limit"})
        self.assertEqual(by_name["get_high_value"], {"min_prize_hint", "limit"})
        self.assertEqual(by_name["get_competition_radar"], {"limit"})

    def test_04_batch_and_unknown_method(self) -> None:
        batch = [
            {"jsonrpc": "2.0", "id": 1, "method": "ping"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
        ]
        self.client.send_obj(batch)
        resp = self.client.read_json()
        self.assertIsInstance(resp, list)
        self.assertEqual(len(resp), 2)
        self.assertEqual([r["id"] for r in resp], [1, 2])

        unknown = self.client.request("resources/list")
        self.assertEqual(unknown["error"]["code"], tm.METHOD_NOT_FOUND)

    def test_05_protocol_errors(self) -> None:
        self.client.send_line("{not json")
        resp = self.client.read_json()
        self.assertIsNone(resp["id"])
        self.assertEqual(resp["error"]["code"], tm.PARSE_ERROR)

        self.client.send_obj({"jsonrpc": "2.0", "id": 77, "method": "ping"})  # 정상 동기화
        self.assertEqual(self.client.read_json()["id"], 77)

        self.client.send_obj({"id": 9, "method": "ping"})  # jsonrpc 누락
        resp = self.client.read_json()
        self.assertEqual(resp["error"]["code"], tm.INVALID_REQUEST)

    def test_06_content_length_framing(self) -> None:
        raw = McpClient(threaded=False)
        try:
            body = json.dumps({"jsonrpc": "2.0", "id": 5, "method": "initialize",
                               "params": {"protocolVersion": "2024-11-05", "capabilities": {}}}).encode("utf-8")
            assert raw.proc.stdin is not None and raw.proc.stdout is not None
            raw.proc.stdin.write(f"Content-Length: {len(body)}\r\n\r\n".encode("ascii") + body)
            raw.proc.stdin.flush()
            header = raw.proc.stdout.readline().decode("ascii")
            self.assertTrue(header.lower().startswith("content-length:"), header)
            length = int(header.split(":", 1)[1].strip())
            blank = raw.proc.stdout.readline()
            self.assertIn(blank, (b"\r\n", b"\n"))
            payload = raw.proc.stdout.read(length)
            resp = json.loads(payload.decode("utf-8"))
            self.assertEqual(resp["id"], 5)
            self.assertEqual(resp["result"]["protocolVersion"], "2024-11-05")
        finally:
            raw.close()


class ToolTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.events = load("events.json")
        cls.radar = load("radar.json")
        cls.meta = load("meta.json")
        cls.client = McpClient()
        cls.client.request("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}})
        cls.client.notify("notifications/initialized")

    @classmethod
    def tearDownClass(cls) -> None:
        cls.client.close()

    def call(self, name: str, arguments=None) -> dict:
        resp = self.client.call_tool(name, arguments)
        self.assertNotIn("error", resp, resp)
        result = resp["result"]
        self.assertFalse(result.get("isError"), result)
        payload = result["structuredContent"]
        # 텍스트 content 와 structuredContent 가 같은 내용인지
        self.assertEqual(json.loads(result["content"][0]["text"]), payload)
        return payload

    def test_search_events_query_channel_days_free_limit(self) -> None:
        p = self.call("search_events", {"query": "네이버페이", "limit": 5})
        self.assertLessEqual(p["count"], 5)
        self.assertEqual(p["count"], 5)
        self.assertEqual(p["data_source"], "local")
        self.assertEqual(p["api_version"], "1")
        self.assertEqual(p["generated_at"], self.meta["generated_at"])
        for item in p["items"]:
            hay = " ".join(str(item.get(k) or "") for k in ("title", "agency", "prize", "method_summary")).casefold()
            self.assertIn("네이버페이", hay)
        expected_total = sum(
            1 for e in self.events
            if "네이버페이" in " ".join(str(e.get(k) or "") for k in ("title", "agency", "prize", "method_summary")).casefold()
        )
        self.assertEqual(p["total_matched"], expected_total)

        p2 = self.call("search_events", {"channel": "youtube", "max_days_left": 3, "free_only": True, "limit": 50})
        for item in p2["items"]:
            self.assertEqual(item["platform"], "youtube")
            self.assertIs(item["requires_fee"], False)
            self.assertIsInstance(item["d_day"], int)
            self.assertGreaterEqual(item["d_day"], 0)
            self.assertLessEqual(item["d_day"], 3)
        ddays = [i["d_day"] for i in p2["items"]]
        self.assertEqual(ddays, sorted(ddays), "마감 임박순 정렬이어야 한다")

    def test_search_events_default_and_multi_token(self) -> None:
        p = self.call("search_events", {})
        self.assertEqual(p["limit"], 20)
        self.assertEqual(p["count"], 20)
        self.assertEqual(p["total_matched"], len(self.events))

        p2 = self.call("search_events", {"query": "신세계 상품권", "limit": 50})
        for item in p2["items"]:
            hay = " ".join(str(item.get(k) or "") for k in ("title", "agency", "prize", "method_summary")).casefold()
            self.assertIn("신세계", hay)
            self.assertIn("상품권", hay)

    def test_get_closing_soon(self) -> None:
        # 스냅샷 d_day 가 아니라 현재 KST 날짜와 deadline 의 차이로 거른다
        today = tm._kst_date()

        def expected(days: int, platform: str | None = None) -> int:
            return sum(
                1 for e in self.events
                if isinstance(e, dict) and tm._in_days(e, days)
                and (platform is None or e.get("platform") == platform)
            )

        p = self.call("get_closing_soon", {"days": 0, "limit": 50})
        self.assertTrue(all(i["d_day"] == 0 for i in p["items"]))
        self.assertEqual(p["total_matched"], expected(0))
        self.assertEqual(p["days"], 0)

        p3 = self.call("get_closing_soon", {"days": 3, "limit": 50})
        self.assertEqual(p3["total_matched"], expected(3))
        self.assertEqual(p3["count"], min(50, p3["total_matched"]))
        self.assertEqual([i["d_day"] for i in p3["items"]], sorted(i["d_day"] for i in p3["items"]))
        for item in p3["items"]:
            self.assertTrue(0 <= item["d_day"] <= 3)
            self.assertEqual(item["d_day"], (date.fromisoformat(item["deadline"]) - today).days)

        pb = self.call("get_closing_soon", {"days": 1, "channel": "blog", "limit": 50})
        self.assertEqual(pb["total_matched"], expected(1, "blog"))
        self.assertTrue(all(i["platform"] == "blog" and i["d_day"] <= 1 for i in pb["items"]))

        # 기본값 days=3
        pd = self.call("get_closing_soon", {})
        self.assertEqual(pd["days"], 3)
        self.assertEqual(pd["count"], min(20, pd["total_matched"]))

    def test_get_high_value(self) -> None:
        p = self.call("get_high_value", {})
        self.assertEqual(p["min_prize_hint"], 50000)
        self.assertEqual(p["count"], 20)
        self.assertIn("추정치", p["note"])
        for item in p["items"]:
            self.assertGreaterEqual(item["prize_estimate_krw"], 50000)
            self.assertIn(item["prize_estimate_basis"], ("is_over_50k", "prize_text"))
            self.assertIn("official_url", item)
        estimates = [i["prize_estimate_krw"] for i in p["items"]]
        self.assertEqual(estimates, sorted(estimates, reverse=True))

        expected_total = sum(
            1 for e in self.events
            if max(tm.estimate_prize_krw(e.get("prize")), 50001 if e.get("is_over_50k") is True else 0) >= 50000
        )
        self.assertEqual(p["total_matched"], expected_total)

        p2 = self.call("get_high_value", {"min_prize_hint": 1_000_000, "limit": 50})
        self.assertTrue(all(i["prize_estimate_krw"] >= 1_000_000 for i in p2["items"]))
        self.assertGreater(p2["total_matched"], 0)

        p3 = self.call("get_high_value", {"min_prize_hint": 0, "limit": 50})
        self.assertGreater(p3["count"], 0)

    def test_get_competition_radar(self) -> None:
        p = self.call("get_competition_radar", {"limit": 3})
        self.assertEqual(p["count"], 3)
        self.assertEqual(p["total_matched"], len(self.radar["items"]))
        self.assertEqual(p["total_matched"], self.radar["count"])
        self.assertEqual(p["radar_generated_at"], self.radar["generated_at"])
        self.assertEqual(p["criteria"]["requires_login"], False)
        for item in p["items"]:
            self.assertIn("radar_tags", item)
            self.assertIs(item["requires_login"], False)
            self.assertIs(item["requires_fee"], False)
            self.assertIn(item["d_day"], (0, 1))

        pd = self.call("get_competition_radar", {})
        self.assertEqual(pd["count"], 20)


class InvalidParamsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.client = McpClient()
        cls.client.request("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}})

    @classmethod
    def tearDownClass(cls) -> None:
        cls.client.close()

    def assert_invalid(self, name: str, arguments) -> None:
        resp = self.client.call_tool(name, arguments)
        self.assertIn("error", resp, f"{name} {arguments} → {resp}")
        self.assertEqual(resp["error"]["code"], tm.INVALID_PARAMS, resp)
        self.assertTrue(resp["error"]["message"])

    def test_unknown_tool(self) -> None:
        self.assert_invalid("delete_everything", {})

    def test_bad_arguments(self) -> None:
        self.assert_invalid("search_events", {"channel": "tiktok"})
        self.assert_invalid("search_events", {"limit": 0})
        self.assert_invalid("search_events", {"limit": 51})
        self.assert_invalid("search_events", {"limit": "10"})
        self.assert_invalid("search_events", {"limit": True})
        self.assert_invalid("search_events", {"max_days_left": -1})
        self.assert_invalid("search_events", {"max_days_left": 9999})
        self.assert_invalid("search_events", {"free_only": "yes"})
        self.assert_invalid("search_events", {"query": "가" * 201})
        self.assert_invalid("search_events", {"query": 123})
        self.assert_invalid("search_events", {"unknown_arg": 1})
        self.assert_invalid("search_events", {"query": " ".join(["단어"] * 9)})
        self.assert_invalid("get_closing_soon", {"days": -1})
        self.assert_invalid("get_closing_soon", {"days": 31})
        self.assert_invalid("get_closing_soon", {"channel": "naver"})
        self.assert_invalid("get_high_value", {"min_prize_hint": -1})  # 음수는 정수지만 범위 밖
        self.assert_invalid("get_high_value", {"min_prize_hint": 1_000_000_001})
        self.assert_invalid("get_competition_radar", {"limit": 51})
        self.assert_invalid("get_competition_radar", {"extra": 1})

    def test_arguments_not_object(self) -> None:
        resp = self.client.request("tools/call", {"name": "search_events", "arguments": [1, 2]})
        self.assertEqual(resp["error"]["code"], tm.INVALID_PARAMS)

    def test_query_is_plain_text_not_a_path_or_url(self) -> None:
        for q in ("../../etc/passwd", "file:///etc/passwd", "https://evil.example/", "<script>alert(1)</script>", ".*"):
            resp = self.client.call_tool("search_events", {"query": q, "limit": 1})
            self.assertNotIn("error", resp, f"{q} → {resp}")
            self.assertFalse(resp["result"].get("isError"))
            self.assertEqual(resp["result"]["structuredContent"]["data_source"], "local")

    def test_missing_arguments_uses_defaults(self) -> None:
        resp = self.client.request("tools/call", {"name": "get_competition_radar"})
        self.assertNotIn("error", resp)
        self.assertFalse(resp["result"]["isError"])
        self.assertEqual(resp["result"]["structuredContent"]["limit"], 20)

    def test_null_optional_arguments_use_defaults(self) -> None:
        resp = self.client.call_tool("search_events", {"query": None, "channel": None, "max_days_left": None,
                                                       "free_only": None, "limit": None})
        self.assertNotIn("error", resp)
        self.assertEqual(resp["result"]["structuredContent"]["count"], 20)


class DataUnavailableTests(unittest.TestCase):
    def test_missing_local_data_returns_is_error(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            client = McpClient(source="local", data_dir=td)
            try:
                client.request("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}})
                resp = client.call_tool("search_events", {"limit": 3})
                self.assertNotIn("error", resp)
                self.assertTrue(resp["result"]["isError"])
                self.assertIn("데이터를 불러올 수 없습니다", resp["result"]["content"][0]["text"])
                # 서버는 죽지 않고 계속 응답한다
                self.assertEqual(client.request("ping")["result"], {})
            finally:
                client.close()


class InProcessSecurityTests(unittest.TestCase):
    def test_remote_url_is_fixed_public_host(self) -> None:
        for name in tm.DATA_FILES:
            url = tm.DataStore.remote_url(name)
            self.assertTrue(url.startswith("https://deepstriker88.github.io/tikkle/data/"), url)
            self.assertTrue(url.endswith(".json"))

    def test_unknown_data_name_rejected(self) -> None:
        store = tm.DataStore(DATA_DIR, source="local")
        for bad in ("../../etc/passwd", "/etc/passwd", "secrets", "events.json", ""):
            with self.assertRaises(KeyError):
                store.get(bad)

    def test_remote_failure_falls_back_to_local(self) -> None:
        store = tm.DataStore(DATA_DIR, source="remote")

        def boom(name: str):
            raise tm.DataUnavailableError("offline (test)")

        store._fetch_remote = boom  # type: ignore[method-assign]
        doc, origin = store.get("events")
        self.assertEqual(origin, "local_fallback")
        self.assertEqual(len(doc), len(load("events.json")))

    def test_remote_success_used_when_online(self) -> None:
        store = tm.DataStore(DATA_DIR, source="remote")
        fake = [{"id": "evt_000000000000"}]
        store._fetch_remote = lambda name: fake  # type: ignore[method-assign]
        doc, origin = store.get("events")
        self.assertEqual(origin, "remote")
        self.assertEqual(doc, fake)
        # 두 번째 호출은 캐시
        again, origin2 = store.get("events")
        self.assertIs(again, doc)
        self.assertEqual(origin2, "remote")

    def test_auto_without_local_uses_remote(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = tm.DataStore(td, source="auto")
            store._fetch_remote = lambda name: {"ok": name}  # type: ignore[method-assign]
            doc, origin = store.get("meta")
            self.assertEqual(origin, "remote")
            self.assertEqual(doc, {"ok": "meta"})

    def test_auto_with_local_does_not_touch_network(self) -> None:
        store = tm.DataStore(DATA_DIR, source="auto")
        store._fetch_remote = lambda name: (_ for _ in ()).throw(AssertionError("network called"))  # type: ignore[method-assign]
        doc, origin = store.get("meta")
        self.assertEqual(origin, "local")
        self.assertEqual(doc["name"], "tikkle")

    def test_both_sources_failing_raises(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = tm.DataStore(td, source="remote")
            store._fetch_remote = lambda name: (_ for _ in ()).throw(tm.DataUnavailableError("offline"))  # type: ignore[method-assign]
            with self.assertRaises(tm.DataUnavailableError):
                store.get("events")

    def test_redirect_to_other_host_is_blocked(self) -> None:
        import io
        import urllib.error
        import urllib.request
        handler = tm._SafeRedirectHandler()
        req = urllib.request.Request("https://deepstriker88.github.io/tikkle/data/events.json")
        with self.assertRaises(urllib.error.HTTPError):
            handler.redirect_request(req, io.BytesIO(b""), 302, "Found", {},
                                     "http://169.254.169.254/latest/meta-data/")
        with self.assertRaises(urllib.error.HTTPError):
            handler.redirect_request(req, io.BytesIO(b""), 302, "Found", {},
                                     "https://evil.example/events.json")
        # 같은 호스트의 https 경로는 허용
        allowed = handler.redirect_request(req, io.BytesIO(b""), 302, "Found", {},
                                           "https://deepstriker88.github.io/tikkle/data/events.json")
        self.assertIsNotNone(allowed)

    def test_prize_estimator(self) -> None:
        self.assertEqual(tm.estimate_prize_krw("네이버페이 5만 원"), 50000)
        self.assertEqual(tm.estimate_prize_krw("신세계 상품권 10만원권 1명 · 5만원 2명"), 100000)
        self.assertEqual(tm.estimate_prize_krw("총상금 260만 원, 커피 쿠폰 (100명)"), 2600000)
        self.assertEqual(tm.estimate_prize_krw("메가커피 3천원권"), 3000)
        self.assertEqual(tm.estimate_prize_krw("기프트카드 50,000원 (100명)"), 50000)
        self.assertEqual(tm.estimate_prize_krw("1억 원"), 100000000)
        self.assertEqual(tm.estimate_prize_krw("네이버페이 포인트"), 0)
        self.assertEqual(tm.estimate_prize_krw(None), 0)
        self.assertEqual(tm.estimate_prize_krw(""), 0)

    def test_no_write_or_network_imports_beyond_urllib(self) -> None:
        import re
        source = SERVER.read_text(encoding="utf-8")
        for banned in ("import requests", "subprocess", "os.system", "eval(", "exec(", "shutil.rmtree",
                       ".write_text(", ".write_bytes(", "socket.", "builtins.open"):
            self.assertNotIn(banned, source, f"금지 패턴: {banned}")
        # 내장 open()·파일 쓰기 호출이 없어야 한다(urlopen·opener.open 같은 urllib 호출만).
        self.assertEqual(re.findall(r"(?<![A-Za-z_.])open\(", source), [])


class RemainingDaysTests(unittest.TestCase):
    """PR #3 Codex P2 — 스냅샷 d_day 대신 deadline 과 현재 KST 날짜로 남은 일수를 계산한다."""

    def test_stale_snapshot_d_day_is_recomputed(self) -> None:
        # 전날 생성된 스냅샷: deadline 12-29 는 d_day=0, deadline 12-30 은 d_day=1 로 굳어 있다
        now = datetime(2026, 12, 30, 0, 5, tzinfo=tm.KST)
        stale_d0 = {"deadline": "2026-12-29", "d_day": 0}  # 어제 D-0 → 오늘은 이미 마감
        stale_d1 = {"deadline": "2026-12-30", "d_day": 1}  # 어제 D-1 → 오늘 D-0
        self.assertEqual(tm._remaining_days(stale_d0, now), -1)
        self.assertEqual(tm._remaining_days(stale_d1, now), 0)
        self.assertFalse(tm._in_days(stale_d0, 0, now))
        self.assertTrue(tm._in_days(stale_d1, 0, now))

    def test_kst_midnight_boundary_2359_vs_0005(self) -> None:
        event = {"deadline": "2026-12-31", "d_day": 2}
        before = datetime(2026, 12, 30, 23, 59, tzinfo=tm.KST)
        after = datetime(2026, 12, 31, 0, 5, tzinfo=tm.KST)
        self.assertEqual(tm._remaining_days(event, before), 1)
        self.assertEqual(tm._remaining_days(event, after), 0)
        self.assertTrue(tm._in_days(event, 1, before))
        self.assertTrue(tm._in_days(event, 0, after))
        # 자정을 넘기면 하루가 줄어 days=0 필터 결과가 갈린다
        next_event = {"deadline": "2027-01-01", "d_day": 3}
        self.assertEqual(tm._remaining_days(next_event, before), 2)
        self.assertEqual(tm._remaining_days(next_event, after), 1)
        self.assertFalse(tm._in_days(next_event, 0, before))
        self.assertFalse(tm._in_days(next_event, 0, after))

    def test_utc_now_uses_kst_date(self) -> None:
        # 2026-12-30 15:05 UTC = 2026-12-31 00:05 KST → KST 날짜(12-31) 기준 D-0
        now_utc = datetime(2026, 12, 30, 15, 5, tzinfo=timezone.utc)
        self.assertTrue(tm._in_days({"deadline": "2026-12-31", "d_day": 2}, 0, now_utc))
        self.assertEqual(tm._remaining_days({"deadline": "2026-12-31", "d_day": 2}, now_utc), 0)

    def test_falls_back_to_snapshot_d_day_only_without_deadline(self) -> None:
        now = datetime(2026, 12, 30, 0, 5, tzinfo=tm.KST)
        self.assertTrue(tm._in_days({"deadline": None, "d_day": 1}, 3, now))
        self.assertFalse(tm._in_days({"deadline": None, "d_day": 5}, 3, now))
        self.assertTrue(tm._in_days({"deadline": "bad-date", "d_day": 1}, 3, now))
        self.assertFalse(tm._in_days({"deadline": None, "d_day": None}, 3, now))
        self.assertFalse(tm._in_days({"deadline": None, "d_day": True}, 3, now))

    def test_tools_use_current_kst_date_and_return_current_d_day(self) -> None:
        events = [
            {"id": "a", "platform": "blog", "deadline": "2026-12-29", "d_day": 0, "title": "어제 마감"},
            {"id": "b", "platform": "blog", "deadline": "2026-12-30", "d_day": 1, "title": "오늘 마감"},
            {"id": "c", "platform": "youtube", "deadline": "2027-01-02", "d_day": 4, "title": "사흘 뒤"},
        ]
        with tempfile.TemporaryDirectory() as td:
            (Path(td) / "events.json").write_text(json.dumps(events, ensure_ascii=False), encoding="utf-8")
            (Path(td) / "meta.json").write_text(
                json.dumps({"generated_at": "2026-12-29T20:43:20+09:00"}), encoding="utf-8")
            store = tm.DataStore(td, source="local")
            orig = tm._now_kst
            try:
                tm._now_kst = lambda: datetime(2026, 12, 30, 0, 5, tzinfo=tm.KST)
                p0 = tm.tool_get_closing_soon(store, {"days": 0})
                self.assertEqual([i["id"] for i in p0["items"]], ["b"])
                self.assertEqual(p0["items"][0]["d_day"], 0)
                p3 = tm.tool_get_closing_soon(store, {"days": 3})
                self.assertEqual([i["id"] for i in p3["items"]], ["b", "c"])
                self.assertEqual([i["d_day"] for i in p3["items"]], [0, 3])
                ps = tm.tool_search_events(store, {"max_days_left": 3, "limit": 50})
                self.assertEqual([i["id"] for i in ps["items"]], ["b", "c"])
                self.assertEqual(ps["total_matched"], 2)
                # 23:59 KST 에는 'b'(12-30)가 D-1 이라 days=0 에 없고 'a'(12-29)가 D-0
                tm._now_kst = lambda: datetime(2026, 12, 29, 23, 59, tzinfo=tm.KST)
                before = tm.tool_get_closing_soon(store, {"days": 0})
                self.assertEqual([i["id"] for i in before["items"]], ["a"])
                self.assertEqual(before["items"][0]["d_day"], 0)
            finally:
                tm._now_kst = orig


if __name__ == "__main__":
    unittest.main(verbosity=2)
