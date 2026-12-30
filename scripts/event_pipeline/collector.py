#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""이벤트 0토큰 수집·2중 핑거프린트 중복제거 파이프라인 (collector.py)

* HTTP만 사용(브라우저 0회 · LLM 토큰 0) · robots.txt 준수 · 요청 간 2초 간격 · 소스 순차 처리.
* 영구 SQLite DB(seen_events.db)에 정규화 URL(fp_url) + (agency, title_ngram)(fp_title) 2중 핑거프린트 저장.
* 개인정보·개인 전용 규정은 이 스크립트/DB/public_events.json 에 넣지 않는다.
  (명의·제외 기관 같은 개인 규정은 별도 비공개 규칙을 전용 병합 단계에서만 적용)

실행:
  python3 scripts/event_pipeline/collector.py            # 수집 + public_events.json 갱신
  python3 scripts/event_pipeline/collector.py --seed-only
  python3 scripts/event_pipeline/collector.py --dry-run
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import re
import sqlite3
import sys
import time
from pathlib import Path
from typing import Any
import urllib.parse
from urllib.parse import urlparse

import requests

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import common as cm  # noqa: E402
import parsers  # noqa: E402
from sources import SOURCES  # noqa: E402

WORKSPACE = HERE.parents[1]
DEFAULT_DB = HERE / "seen_events.db"
REPORTS_DIR = WORKSPACE / "reports"
DIST_DIR = HERE / "dist"
YOUTUBE_CHANNELS_DEFAULT = HERE / "youtube_channels.json"

UA = "tikkle-collector/1.0 (+https://github.com/deepstriker88/tikkle/issues)"
HEADERS = {
    "User-Agent": UA,
    "Accept-Language": "ko-KR,ko;q=0.9,en;q=0.4",
    "Accept": "*/*",
}


PLATFORM_DEFAULT_ANNOUNCE = {
    "instagram": "해당 인스타 게시물·DM/댓글",
    "youtube": "유튜브 커뮤니티·고정댓글",
    "blog": "블로그 댓글 답글·쪽지·이메일",
    "survey": "기관 공지·이메일",
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  uid TEXT UNIQUE,
  fp_url TEXT,
  fp_title TEXT,
  agency TEXT, agency_norm TEXT,
  title TEXT, title_norm TEXT, title_core TEXT,
  prize TEXT, winners TEXT,
  deadline TEXT, announce_date TEXT, announce_channel TEXT,
  method TEXT, url TEXT, platform TEXT, source_site TEXT, sources TEXT,
  flags TEXT, region_limit TEXT,
  is_over_50k INTEGER, winner_count INTEGER,
  first_seen TEXT, last_seen TEXT, seen_count INTEGER DEFAULT 1, updated_at TEXT,
  public_ok INTEGER DEFAULT 1
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_events_fp_url ON events(fp_url) WHERE fp_url IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_events_title_norm ON events(title_norm);
CREATE INDEX IF NOT EXISTS idx_events_first_seen ON events(first_seen);
CREATE TABLE IF NOT EXISTS event_ngrams (
  event_id INTEGER, ngram_hash TEXT, PRIMARY KEY(event_id, ngram_hash)
);
CREATE INDEX IF NOT EXISTS idx_event_ngram ON event_ngrams(ngram_hash);
CREATE TABLE IF NOT EXISTS ref_urls (url_key TEXT PRIMARY KEY, src TEXT);
CREATE TABLE IF NOT EXISTS ref_ngrams (ngram_hash TEXT, line_id TEXT, src TEXT);
CREATE INDEX IF NOT EXISTS idx_ref_ngram ON ref_ngrams(ngram_hash);
CREATE TABLE IF NOT EXISTS robots (host TEXT PRIMARY KEY, robots_url TEXT, status INTEGER, body TEXT, fetched_at TEXT);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS event_stats (
  stat_key TEXT PRIMARY KEY, url_key TEXT, title_norm TEXT, comments INTEGER, winners INTEGER,
  odds REAL, source TEXT, updated_at TEXT, agency_norm TEXT, platform TEXT
);
CREATE TABLE IF NOT EXISTS runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT, run_at TEXT, date TEXT,
  sources_ok INTEGER, sources_fail INTEGER, fetched INTEGER, new_count INTEGER, dup_count INTEGER,
  duration_ms INTEGER, details TEXT
);
-- 자동 발굴 유튜브 채널 영속 저장소: Scheduled Actions 는 seen_events.db 만 캐시하므로
-- youtube_channels.json 만으로는 다음 실행에서 휘발된다. 이 테이블을 실행 시작 시 JSON 와치리스트에 병합한다.
CREATE TABLE IF NOT EXISTS discovered_channels (
  channel_id TEXT PRIMARY KEY, handle TEXT, name TEXT, group_name TEXT, added TEXT, via TEXT, updated_at TEXT
);
-- 유튜브 숨은 이벤트 3단 스캔 결과(제목에 이벤트 키워드가 없는 최근 영상) — 검사 완료 video_id 는 재요청 0회.
-- verdict: event(후보 등록) / none(이벤트 아님) · stage: desc(설명란)·comment(고정댓글)·caption(자동자막)
CREATE TABLE IF NOT EXISTS youtube_video_scan (
  video_id TEXT PRIMARY KEY, channel_id TEXT, published TEXT,
  verdict TEXT, stage TEXT, snippet TEXT, flags TEXT, deadline TEXT, scanned_at TEXT
);
"""


def connect(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    # 구버전 DB 마이그레이션: event_stats 에 동일 이벤트 판별용 agency_norm·platform 컬럼 추가
    cols = {r[1] for r in conn.execute("PRAGMA table_info(event_stats)").fetchall()}
    for c in ("agency_norm", "platform"):
        if c not in cols:
            conn.execute(f"ALTER TABLE event_stats ADD COLUMN {c} TEXT")
    # 구버전 DB 마이그레이션: youtube_video_scan 에 참여 조건 플래그(캐시 재출력용) 컬럼 추가
    ycols = {r[1] for r in conn.execute("PRAGMA table_info(youtube_video_scan)").fetchall()}
    if ycols and "flags" not in ycols:
        conn.execute("ALTER TABLE youtube_video_scan ADD COLUMN flags TEXT")
    if ycols and "deadline" not in ycols:
        conn.execute("ALTER TABLE youtube_video_scan ADD COLUMN deadline TEXT")
    return conn


def decode_body(r) -> str:
    """응답 본문 디코딩 — Content-Type 에 charset 이 없을 때 requests 가 ISO-8859-1 로 읽어 한글이 깨지는 것을 막는다."""
    ctype = (r.headers.get("content-type") or "").lower()
    if "charset=" in ctype:
        return r.text
    raw = r.content or b""
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        head = raw[:4096].lower()
        if b"charset=euc-kr" in head or b"charset=cp949" in head or b"charset=ks_c_5601" in head:
            return raw.decode("cp949", errors="replace")
        enc = r.apparent_encoding or "utf-8"
        return raw.decode(enc, errors="replace")


def set_meta(conn, k, v):
    conn.execute("INSERT INTO meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                 (k, str(v)))


def get_meta(conn, k, default=None):
    r = conn.execute("SELECT value FROM meta WHERE key=?", (k,)).fetchone()
    return r["value"] if r else default


def uid_of(fp_url: str | None, fp_title: str) -> str:
    return "evt_" + hashlib.sha1(((fp_url or "") + "|" + fp_title).encode("utf-8")).hexdigest()[:12]


# ──────────────────────────────────────────────────────────────
# 초기 시드 (공개 전용 수집기 — 별도 시드 없음, 수집 소스에서 채움)
# ──────────────────────────────────────────────────────────────
def ensure_seeded(conn, today: datetime.date) -> None:
    """공개 전용 수집기: 별도 시드 없음(수집 소스에서 채움). 호환용 seeded 플래그만 기록."""
    if get_meta(conn, "seeded") == "1":
        return
    set_meta(conn, "seeded", "1")
    set_meta(conn, "seeded_at", cm.now_kst().isoformat(timespec="seconds"))
    conn.commit()


# ──────────────────────────────────────────────────────────────
# robots.txt · HTTP
# ──────────────────────────────────────────────────────────────
def robots_allowed(conn, url: str, session: requests.Session, timeout: float, delay: float,
                   last_req: list[float]) -> tuple[bool, str]:
    pu = urlparse(url)
    host = (pu.netloc or "").lower()
    today_iso = cm.today_kst().isoformat()
    row = conn.execute("SELECT status, body, fetched_at FROM robots WHERE host=?", (host,)).fetchone()
    if row and str(row["fetched_at"] or "").startswith(today_iso):
        status, body = row["status"], row["body"] or ""
    else:
        robots_url = f"{pu.scheme}://{host}/robots.txt"
        wait = delay - (time.time() - last_req[0])
        if wait > 0:
            time.sleep(wait)
        try:
            r = session.get(robots_url, timeout=timeout)
            last_req[0] = time.time()
            status, body = r.status_code, (r.text or "")[:200000]
        except Exception:
            status, body = 0, ""
        conn.execute("""INSERT INTO robots(host, robots_url, status, body, fetched_at) VALUES(?,?,?,?,?)
                        ON CONFLICT(host) DO UPDATE SET status=excluded.status, body=excluded.body,
                        fetched_at=excluded.fetched_at""",
                     (host, robots_url, status, body, cm.now_kst().isoformat(timespec="seconds")))
        conn.commit()
    if status != 200 or not body.strip():
        return True, f"robots {status} (규칙 없음 → 허용)"
    # 작은 파서: User-agent 그룹 중 '*' 또는 우리 UA 토큰
    groups, agents, rules = [], [], []
    for line in body.splitlines():
        line = line.split("#")[0].strip()
        if not line or ":" not in line:
            continue
        k, v = line.split(":", 1)
        k, v = k.strip().lower(), v.strip()
        if k == "user-agent":
            if rules:
                groups.append((agents, rules)); agents, rules = [], []
            agents.append(v.lower())
        elif k in ("allow", "disallow"):
            rules.append((k, v))
    if rules:
        groups.append((agents, rules))
    active = []
    for ags, rs in groups:
        if "*" in ags or any("pickleeventpipeline" in a for a in ags):
            active.extend(rs)
    if not active:
        return True, "robots 200 (해당 규칙 없음 → 허용)"
    path = pu.path or "/"
    if pu.query:
        path += "?" + pu.query
    best = None
    for k, v in active:
        if v == "":
            continue
        if path.startswith(v):
            if best is None or len(v) > len(best[1]):
                best = (k, v)
    if best and best[0] == "disallow":
        return False, f"robots Disallow {best[1]}"
    return True, "robots 허용"


def polite_get(session: requests.Session, url: str, timeout: float, delay: float,
               last_req: list[float], retries: int = 1, headers: dict | None = None) -> requests.Response:
    last_err = None
    for attempt in range(retries + 1):
        wait = delay - (time.time() - last_req[0])
        if wait > 0:
            time.sleep(wait)
        try:
            r = session.get(url, timeout=timeout, headers=headers) if headers else session.get(url, timeout=timeout)
            last_req[0] = time.time()
            if r.status_code >= 500 and attempt < retries:
                time.sleep(max(delay, 2.0))
                continue
            return r
        except Exception as e:
            last_req[0] = time.time()
            last_err = e
            if attempt < retries:
                time.sleep(max(delay, 2.0))
    raise last_err  # type: ignore


# ──────────────────────────────────────────────────────────────
# 후보 정규화·중복 판정·저장
# ──────────────────────────────────────────────────────────────
def build_record(cand: dict, src: dict, today: datetime.date) -> dict:
    org = cm.clean(cand.get("org"))
    title = cm.clean(cand.get("title"))
    prize = cm.clean(cand.get("prize"))
    winners = cm.clean(cand.get("winners"))
    if str(winners).strip() in ("0", "0명"):
        winners = ""  # 한푼줍줍 data-winners="0" 은 '0명'이 아니라 '미공개'
    url = cm.clean(cand.get("url"))
    steps = cand.get("steps") or []
    how = cm.clean(cand.get("how"))
    method = how
    if steps:
        st = " → ".join(str(s) for s in steps if str(s).strip())
        if st and st not in method:
            method = (method + " | " if method else "") + st
    if not method:
        method = cm.clean(f"{cand.get('channel') or ''}".strip())
    deadline = cm.sanitize_deadline(cm.parse_date(cand.get("deadline"), today), today)
    announce = cm.parse_date(cand.get("announce"), today)
    media = cm.classify_media(cand, url)
    platform = cm.PUBLIC_PLATFORMS.get(media, "survey")
    text_all = " ".join(str(x) for x in [title, org, prize, how, cand.get("note"), " ".join(map(str, steps))] if x)
    flags = sorted(set(cm.detect_flags(text_all)) | set(f for f in (cand.get("extra_flags") or []) if f))
    region_limit = cm.region_limit_of(text_all) if "region" in flags else None
    noise = cm.noise_reason(org, title, prize, deadline, method, url, flags)
    if noise is None and cm.past_year_reason(title, today):
        noise = "past_year"  # 과거 연도 게시물 자동 차단(예: 2025년 이전)
    org = cm.clean_agency(org, title)
    ptype = cm.prize_type_of(f"{prize} {winners}")
    if not prize and not winners:
        ptype = "금액미표기(모호)"
    is_over = 1 if ptype == "5만원초과" else (0 if ptype == "5만원이하(비과세)" else None)
    wc = cm.parse_winner_count(f"{prize} {winners}")
    if wc is None:
        m = re.search(r"\d+", winners or "")
        wc = int(m.group(0)) if m else None
    wc = cm.sanitize_winner_count(wc)
    if not winners and wc is None:
        pass
    org_norm = cm.norm_org(org)
    core = cm.title_core(title, org)
    ngrams = cm.make_ngrams(core)
    fp_title = cm.fp_title_hash(org_norm, ngrams)
    fp_url = cm.url_key(url) if url else None
    uid = uid_of(fp_url, fp_title) if fp_url else uid_of(None, fp_title + "|" + cm.norm_nospace(title))
    ann_channel = PLATFORM_DEFAULT_ANNOUNCE.get(platform, "기관 공지·이메일")
    return {
        "uid": uid, "fp_url": fp_url, "fp_title": fp_title,
        "agency": org[:120], "agency_norm": org_norm[:80],
        "title": title[:240], "title_norm": cm.norm_title(title)[:240], "title_core": core[:240],
        "prize": prize[:240], "winners": winners[:120],
        "deadline": deadline, "announce_date": announce, "announce_channel": ann_channel[:120],
        "method": cm.sanitize_text(method, 240), "url": url[:600], "platform": platform,
        "source_site": src["name"], "sources": [src["name"]],
        "flags": flags, "region_limit": region_limit,
        "is_over_50k": is_over, "winner_count": wc,
        "ngram_hashes": cm.ngram_hash(core),
        "ngram_count": len(ngrams),
        "noise_reason": noise,
    }


def find_duplicate(conn, rec: dict, ngram_hashes: list[str]) -> tuple[bool, str, int | None]:
    # (1) 정규화 URL 일치
    if rec["fp_url"]:
        r = conn.execute("SELECT id FROM events WHERE fp_url=?", (rec["fp_url"],)).fetchone()
        if r:
            return True, "url:events", r["id"]
        r = conn.execute("SELECT src FROM ref_urls WHERE url_key=?", (rec["fp_url"],)).fetchone()
        if r:
            return True, f"url:seed({r['src']})", None
    # (2) 제목 정규화 완전 일치(기관 일치·표지 불일치 없음까지 확인 — 타 기관 동명 이벤트 오탐 금지)
    tn = rec["title_norm"]
    if tn and len(tn) >= 4:
        rows = conn.execute(
            "SELECT id, agency, agency_norm, title, title_norm, title_core FROM events WHERE title_norm=?", (tn,)
        ).fetchall()
        for ev in rows:
            if cm.title_same_event(rec["title"], rec["agency"], ev["title"], ev["agency"],
                                   rec["title_core"], ev["title_core"]):
                return True, "title:exact", ev["id"]
    # (3) n-gram 블로킹 → 기관 일치·회차/매체 구분·제목 유사도로 같은 이벤트 확인
    if ngram_hashes:
        ph = ",".join("?" * len(ngram_hashes))
        rows = conn.execute(
            f"""SELECT g.event_id AS eid, COUNT(*) AS c FROM event_ngrams g
                WHERE g.ngram_hash IN ({ph}) GROUP BY g.event_id ORDER BY c DESC LIMIT 40""",
            ngram_hashes).fetchall()
        for row in rows:
            ev = conn.execute(
                "SELECT id, agency, agency_norm, title, title_norm, title_core FROM events WHERE id=?",
                (row["eid"],)).fetchone()
            if not ev:
                continue
            if cm.title_same_event(rec["title"], rec["agency"], ev["title"], ev["agency"],
                                   rec["title_core"], ev["title_core"]):
                return True, f"title:similar({row['c']})", ev["id"]
        # (4) notes/winner-check-index 라인 n-그램 (10-gram 전용 · 같은 라인에서 2개 이상 일치)
        if len(rec["title_core"]) >= 12:
            long_hashes = cm.ngram_hash_long(rec["title_core"])
            if long_hashes:
                lph = ",".join("?" * len(long_hashes))
                r = conn.execute(
                    f"""SELECT line_id, COUNT(*) AS c FROM ref_ngrams WHERE ngram_hash IN ({lph})
                        GROUP BY line_id HAVING c >= 2 ORDER BY c DESC LIMIT 1""",
                    long_hashes).fetchone()
                if r:
                    return True, f"ngram:seed({r['c']})", None
    return False, "", None


def store_new(conn, rec: dict, today_iso: str, public_ok: int = 1) -> int:
    now_iso = cm.now_kst().isoformat(timespec="seconds")
    cur = conn.execute(
        """INSERT INTO events(uid, fp_url, fp_title, agency, agency_norm, title, title_norm, title_core,
           prize, winners, deadline, announce_date, announce_channel, method, url, platform, source_site,
           sources, flags, region_limit, is_over_50k, winner_count, first_seen, last_seen, seen_count,
           updated_at, public_ok)
           VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (rec["uid"], rec["fp_url"], rec["fp_title"], rec["agency"], rec["agency_norm"], rec["title"],
         rec["title_norm"], rec["title_core"], rec["prize"], rec["winners"], rec["deadline"],
         rec["announce_date"], rec["announce_channel"], rec["method"], rec["url"], rec["platform"],
         rec["source_site"], json.dumps(rec["sources"], ensure_ascii=False),
         json.dumps(rec["flags"], ensure_ascii=False), rec["region_limit"], rec["is_over_50k"],
         rec["winner_count"], today_iso, today_iso, 1, now_iso, public_ok))
    eid = cur.lastrowid
    if rec["ngram_hashes"]:
        conn.executemany("INSERT OR IGNORE INTO event_ngrams(event_id, ngram_hash) VALUES(?,?)",
                         [(eid, h) for h in rec["ngram_hashes"]])
    return eid


def touch_existing(conn, eid: int, today_iso: str):
    now_iso = cm.now_kst().isoformat(timespec="seconds")
    conn.execute("UPDATE events SET last_seen=?, seen_count=seen_count+1, updated_at=? WHERE id=?",
                 (today_iso, now_iso, eid))


# ──────────────────────────────────────────────────────────────
# 메인 수집 실행
# ──────────────────────────────────────────────────────────────

# ──────────────────────────────────────────────────────────────
# 유튜브 소규모 채널 수집 (2026-12-29)
#   youtube_search   : 키워드 검색 결과 HTML(ytInitialData) → 이벤트 필터 통과 영상 + 채널 자동 누적
#   youtube_channels : 와치리스트(youtube_channels.json) 각 채널의 RSS(최신 업로드 제목) + 게시물(/posts) HTML
#   * 요청은 args.yt_delay 간격으로 순차 전송, 1회 실행 합계 args.yt_max_requests 상한.
#   * 실패한 채널은 조용히 건너뛰고(다음 실행 재시도) 나머지 채널은 계속 진행한다.
# ──────────────────────────────────────────────────────────────
class YTBudgetExceeded(Exception):
    pass


def load_discovered_channels(conn) -> list[dict]:
    """seen_events.db 에 영속화된 자동 발굴 채널 목록(다음 실행에서 JSON 와치리스트로 병합)."""
    if conn is None:
        return []
    try:
        rows = conn.execute(
            "SELECT channel_id, handle, name, group_name, added, via FROM discovered_channels "
            "ORDER BY added, channel_id").fetchall()
    except Exception:
        return []
    out = []
    for r in rows:
        cid = str(r["channel_id"] or "")
        if not cid.startswith("UC"):
            continue
        out.append({"channel_id": cid, "handle": cm.clean(r["handle"] or ""), "name": cm.clean(r["name"] or ""),
                    "group": cm.clean(r["group_name"] or "자동수집"), "auto": True,
                    "added": r["added"] or "", "via": r["via"] or ""})
    return out


def save_discovered_channels(conn, entries: list[dict]) -> int:
    """자동 발굴 채널을 seen_events.db(discovered_channels)에 저장 — Actions 캐시(seen_events.db)와 함께 영속된다."""
    if conn is None or not entries:
        return 0
    now = cm.now_kst().isoformat(timespec="seconds")
    n = 0
    for e in entries:
        cid = str((e or {}).get("channel_id") or "")
        if not cid.startswith("UC"):
            continue
        conn.execute(
            """INSERT INTO discovered_channels(channel_id, handle, name, group_name, added, via, updated_at)
               VALUES(?,?,?,?,?,?,?)
               ON CONFLICT(channel_id) DO UPDATE SET handle=excluded.handle, name=excluded.name,
               group_name=excluded.group_name, via=excluded.via, updated_at=excluded.updated_at""",
            (cid, cm.clean(e.get("handle") or ""), cm.clean(e.get("name") or ""),
             cm.clean(e.get("group") or "자동수집"), e.get("added") or "", e.get("via") or "", now))
        n += 1
    return n


def flush_discovered_channels(conn, watch: dict) -> int:
    """watch 에서 이번 실행에 새로 발굴된 채널(pending_db)을 DB 에 기록한다."""
    pend = list(watch.get("pending_db") or [])
    if not pend:
        return 0
    n = save_discovered_channels(conn, pend)
    conn.commit()
    watch["pending_db"] = []
    return n


def load_youtube_channels(path: Path, conn=None) -> dict:
    doc = {}
    if path.exists():
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            doc = {}
    if not isinstance(doc, dict):
        doc = {}
    doc.setdefault("channels", [])
    doc.setdefault("version", 1)
    doc.setdefault("_comment", "티끌모아 유튜브 와치리스트. channels 배열에 한 줄(handle 또는 channel_id)만 추가하면 다음 실행부터 매일 수집됩니다.")
    ids = {str(ch.get("channel_id")) for ch in doc["channels"] if isinstance(ch, dict) and ch.get("channel_id")}
    dirty = False
    # seen_events.db 에 영속화된 자동 발굴 채널을 JSON 와치리스트에 병합(중복 channel_id 제외)
    for entry in load_discovered_channels(conn):
        if entry["channel_id"] in ids:
            continue
        doc["channels"].append(entry)
        ids.add(entry["channel_id"])
        dirty = True
    return {"doc": doc, "ids": ids, "dirty": dirty, "pending_db": []}


def save_youtube_channels(path: Path, watch: dict) -> None:
    doc = watch["doc"]
    doc["updated_at"] = cm.now_kst().isoformat(timespec="seconds")
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)
    watch["dirty"] = False


def add_watch_channel(watch: dict, ch: dict, today_iso: str, via: str, max_channels: int) -> bool:
    """검색 결과(이벤트 제목 통과 영상)에서 나온 채널을 와치리스트에 자동 누적."""
    cid = str((ch or {}).get("channel_id") or "")
    if not cid.startswith("UC"):
        return False
    doc = watch["doc"]
    if cid in watch["ids"] or len(doc["channels"]) >= max_channels:
        return False
    entry = {"channel_id": cid, "handle": cm.clean(ch.get("handle") or ""), "name": cm.clean(ch.get("name") or ""),
             "group": "자동수집", "auto": True, "added": today_iso, "via": via[:80]}
    doc["channels"].append(entry)
    watch["ids"].add(cid)
    watch["dirty"] = True
    # JSON 은 Scheduled Actions 실행 간 휘발될 수 있으므로 DB(discovered_channels)에도 저장 대기
    watch.setdefault("pending_db", []).append(entry)
    return True


def _yt_get(session, url: str, params: dict, args, last_req: list[float], budget: dict):
    if budget["requests"] >= budget["max"]:
        raise YTBudgetExceeded()
    wait = args.yt_delay - (time.time() - last_req[0])
    if wait > 0:
        time.sleep(wait)
    r = session.get(url, params=params, timeout=args.timeout)
    last_req[0] = time.time()
    budget["requests"] += 1
    return r


# 와치리스트 자동 누적은 주제(공구·IT·데스크테리어·키보드·가전) 검색어에서만 — 일반 키워드(구독자 이벤트 등)는
# 무관한 채널이 섞여 들어오므로 자동 등록하지 않는다.
WATCHLIST_QUERY_HINTS = ("공구", "키보드", "데스크", "IT ", "아이티", "가전", "모니터", "커스텀", "기기")


def collect_youtube_search(session, src, today, args, last_req, budget, watch):
    queries = (src.get("parser_kw") or {}).get("queries") or []
    cands, per_query, added = [], [], []
    q_ok = 0
    start = budget["requests"]
    for q in queries:
        try:
            r = _yt_get(session, "https://www.youtube.com/results",
                        {"search_query": q, "sp": "EgIQAQ%3D%3D", "hl": "ko", "gl": "KR"}, args, last_req, budget)
        except YTBudgetExceeded:
            break
        except Exception as e:
            per_query.append({"q": q, "error": type(e).__name__})
            continue
        if r.status_code != 200:
            per_query.append({"q": q, "status": r.status_code})
            continue
        q_ok += 1
        entries = parsers._yt_search_entries(decode_body(r), today, q)
        allow_add = any(k in q for k in WATCHLIST_QUERY_HINTS)
        for cand, ch in entries:
            cands.append(cand)
            if watch is not None and allow_add and not args.yt_no_auto_add and not args.dry_run:
                if add_watch_channel(watch, ch, today.isoformat(), f"youtube_search:{q}", args.yt_max_channels):
                    added.append(ch.get("handle") or ch.get("name") or ch.get("channel_id"))
        per_query.append({"q": q, "n": len(entries)})
    if watch is not None and watch.get("dirty") and not args.dry_run:
        save_youtube_channels(Path(args.youtube_channels), watch)
    stats = {"requests": budget["requests"] - start, "queries_total": len(queries), "queries_ok": q_ok,
             "added_channels": added, "per_query": per_query}
    return cands, stats


def yt_scan_get(conn, video_id: str):
    """숨은 이벤트 3단 스캔 결과 조회(검사 완료 video_id 재요청 0회용)."""
    if conn is None or not video_id:
        return None
    try:
        r = conn.execute("SELECT verdict, stage, snippet, flags, deadline FROM youtube_video_scan WHERE video_id=?",
                         (video_id,)).fetchone()
    except Exception:
        return None
    return dict(r) if r else None


def yt_scan_put(conn, video_id: str, channel_id: str, published: str, verdict: str,
                stage: str = "", snippet: str = "", flags: list | None = None, deadline: str = "") -> None:
    if conn is None or not video_id:
        return
    now_iso = cm.now_kst().isoformat(timespec="seconds")
    try:
        conn.execute(
            """INSERT INTO youtube_video_scan(video_id, channel_id, published, verdict, stage, snippet, flags, deadline, scanned_at)
               VALUES(?,?,?,?,?,?,?,?,?)
               ON CONFLICT(video_id) DO UPDATE SET verdict=excluded.verdict, stage=excluded.stage,
               snippet=excluded.snippet, flags=excluded.flags, deadline=excluded.deadline, scanned_at=excluded.scanned_at""",
            (video_id, channel_id or "", published or "", verdict, stage or "", (snippet or "")[:300],
             json.dumps(sorted(set(flags or [])), ensure_ascii=False), deadline or "", now_iso))
    except Exception:
        pass


def _yt_evidence_extra(hit: str, full_text: str, today) -> dict:
    """3단 매칭 증거 — 참여 조건 플래그와 마감일을 매칭 조각이 아니라 원문 전체에서 뽑는다.

    (고정댓글·자막은 '마감: 12/31' 이 참여 안내 몇 줄 아래 있을 수 있음)
    """
    dl = parsers.yt_extract_deadline(hit or "", today) or parsers.yt_extract_deadline(full_text or "", today)
    return {"flags": cm.detect_flags(full_text or ""), "deadline": dl or ""}


def _yt_detail_probe(session, item: dict, args, last_req, budget: dict, detail_budget: dict, today=None) -> tuple:
    """3단: 시청 페이지 1회로 고정댓글(있으면) + 한국어 자막(있으면)을 확인한다.

    반환: (stage, snippet, finished, extra). extra = {"flags": [...], "deadline": "YYYY-MM-DD"}.
      · 매칭되면 stage="comment"/"caption" · 아니면 ("", "", finished, {}).
      · finished=False 는 요청 실패·예산 소진 등 '미완료' — 이 경우 collector 는 verdict 를 저장하지 않아
        다음 실행에서 재시도한다(일시적 실패를 '이벤트 없음'으로 굳히지 않는다).
    """
    vid = item["video_id"]
    if budget["requests"] >= budget["max"] or detail_budget["used"] >= detail_budget["max"]:
        return "", "", False, {}
    try:
        r = _yt_get(session, f"https://www.youtube.com/watch?v={vid}", {"hl": "ko", "gl": "KR"},
                    args, last_req, budget)
    except YTBudgetExceeded:
        return "", "", False, {}
    except Exception:
        # 연결 오류·타임아웃도 시도한 요청으로 예산에 잡는다(장애 시 무한 재시도 방지)
        last_req[0] = time.time()
        budget["requests"] += 1
        detail_budget["used"] += 1
        return "", "", False, {}
    detail_budget["used"] += 1
    if r.status_code != 200:
        return "", "", False, {}
    meta = parsers.youtube_watch_meta(decode_body(r))
    title = item["title"]
    finished = True
    # ① 고정댓글 — InnerTube /youtubei/v1/next POST 1회
    tok = meta.get("comments_token") or ""
    if tok and meta.get("api_key"):
        if budget["requests"] >= budget["max"] or detail_budget["used"] >= detail_budget["max"]:
            return "", "", False, {}
        wait = args.yt_delay - (time.time() - last_req[0])
        if wait > 0:
            time.sleep(wait)
        charged = False
        try:
            payload = {"context": {"client": {"clientName": "WEB",
                                              "clientVersion": meta.get("client_version") or "",
                                              "hl": "ko", "gl": "KR"}},
                       "continuation": tok}
            pr = session.post("https://www.youtube.com/youtubei/v1/next",
                              params={"key": meta["api_key"], "prettyPrint": "false"},
                              json=payload, timeout=args.timeout)
            last_req[0] = time.time()
            budget["requests"] += 1
            detail_budget["used"] += 1
            charged = True
            if pr.status_code == 200:
                pinned = parsers.youtube_pinned_comment(pr.text)
                if pinned:
                    hit = cm.youtube_hidden_event_match(title, pinned)
                    if hit:
                        # 참여 조건 플래그·마감일은 매칭 조각이 아니라 고정댓글 전체에서 뽑는다
                        return "comment", hit, True, _yt_evidence_extra(hit, pinned, today)
            else:
                finished = False
        except Exception:
            if not charged:  # 실패한 POST 도 시도한 요청으로 예산에 잡는다
                last_req[0] = time.time()
                budget["requests"] += 1
                detail_budget["used"] += 1
            finished = False
    # ② 한국어 자막(timedtext) — 있으면 1회 (자막은 길어서 20,000자까지 본다)
    curl = meta.get("caption_url") or ""
    if curl:
        if budget["requests"] >= budget["max"] or detail_budget["used"] >= detail_budget["max"]:
            return "", "", False, {}
        try:
            r2 = _yt_get(session, curl, {}, args, last_req, budget)
        except YTBudgetExceeded:
            return "", "", False, {}
        except Exception:
            last_req[0] = time.time()
            budget["requests"] += 1
            detail_budget["used"] += 1
            return "", "", False, {}
        detail_budget["used"] += 1
        if r2.status_code == 200:
            cap = parsers.youtube_caption_text(decode_body(r2))
            if cap:
                hit = cm.youtube_hidden_event_match(title, cap, max_len=20000)
                if hit:
                    return "caption", hit, True, _yt_evidence_extra(hit, cap, today)
        else:
            finished = False
    return "", "", finished, {}


def collect_youtube_channels(session, src, today, args, last_req, budget, watch, conn=None):
    """유튜브 채널 와치리스트 수집 — 제목(1단) + 숨은 이벤트 3단 스캔(설명란·고정댓글·자막).

    · 1단 제목: 기존 youtube_event_reason 필터 그대로(제목에 이벤트가 있으면 매 실행 후보).
    · 2단 설명란: RSS 에 함께 오는 설명으로 판정 — 추가 요청 0회, 최근 yt_desc_days(기본 14)일만.
    · 3단 고정댓글·한국어 자동자막: 최근 yt_detail_days(기본 7)일 영상만, 영상당 최대 3요청
      (시청 페이지 1 + 고정댓글 continuation 1 + timedtext 1), 실행당 yt_detail_max_requests 상한.
    · 검사 완료된 video_id 는 seen_events.db(youtube_video_scan)에 남겨 재요청 0회.
      (이벤트로 판정된 영상은 저장된 매칭 조각으로 후보만 재생성한다.)
    """
    doc = watch["doc"]
    channels = list(doc.get("channels") or [])
    cands = []
    ok = fail = rss_ok = posts_ok = resolved = 0
    start = budget["requests"]
    day = today.toordinal()
    posts_all = getattr(args, "yt_posts_all", False)
    desc_days = int(getattr(args, "yt_desc_days", 14))
    detail_days = int(getattr(args, "yt_detail_days", 7))
    detail_budget = {"used": 0, "max": int(getattr(args, "yt_detail_max_requests", 150))}
    pending = []  # 3단 대기: (published, item)
    hstats = {"desc_hits": 0, "comment_hits": 0, "caption_hits": 0, "scan_cached": 0,
              "detail_videos": 0, "detail_requests": 0, "skipped_old": 0, "detail_retry": 0}
    for idx, ch in enumerate(channels):
        if budget["requests"] >= budget["max"]:
            break
        if not isinstance(ch, dict):
            continue
        cid = str(ch.get("channel_id") or "").strip()
        handle = str(ch.get("handle") or "").strip()
        name = cm.clean(ch.get("name") or "")
        try:
            if not cid:
                # 핸들만 적어 둔 수동 등록 채널: 채널 페이지 HTML 1회로 channel_id 확인 후 JSON에 저장
                if not handle:
                    fail += 1
                    continue
                url = "https://www.youtube.com/" + urllib.parse.quote(handle) if handle.startswith("@") else handle
                r = _yt_get(session, url, {"hl": "ko", "gl": "KR"}, args, last_req, budget)
                if r.status_code != 200:
                    fail += 1
                    continue
                meta = parsers.youtube_channel_meta(decode_body(r))
                if not meta.get("channel_id"):
                    fail += 1
                    continue
                cid = meta["channel_id"]
                ch["channel_id"] = cid
                if meta.get("name") and not name:
                    name = meta["name"]
                    ch["name"] = name
                if meta.get("handle") and not handle:
                    ch["handle"] = meta["handle"]
                watch["ids"].add(cid)
                watch["dirty"] = True
                resolved += 1
            cname = name or handle or cid
            r = _yt_get(session, "https://www.youtube.com/feeds/videos.xml", {"channel_id": cid}, args, last_req, budget)
            if r.status_code == 200:
                rss_ok += 1
                items = parsers.youtube_rss_items(decode_body(r), today, cname, cid)
                for it in items:
                    vid = it["video_id"]
                    # 1단: 제목 필터(기존) — 매 실행 그대로 후보
                    if cm.youtube_event_reason(it["title"]) is None:
                        cands.append(parsers.youtube_video_candidate(it, today, "title"))
                        continue
                    # 이미 검사한 영상은 재요청 0회 — 판정만 재사용
                    row0 = yt_scan_get(conn, vid)
                    if row0:
                        if row0.get("verdict") == "event":
                            c0 = parsers.youtube_video_candidate(
                                it, today, row0.get("stage") or "desc", row0.get("snippet") or "")
                            try:
                                f0 = json.loads(row0.get("flags") or "[]")
                            except Exception:
                                f0 = []
                            if f0:
                                c0["extra_flags"] = sorted(set(c0.get("extra_flags") or []) | set(f0))
                            if row0.get("deadline"):
                                c0["deadline"] = row0["deadline"]
                            cands.append(c0)
                        hstats["scan_cached"] += 1
                        continue
                    pub_d = it.get("published_date")
                    age = (today - pub_d).days if pub_d else None
                    if age is None or age > desc_days:
                        hstats["skipped_old"] += 1
                        continue
                    # 2단: 설명란 — RSS 동봉 텍스트라 추가 요청 0회
                    hit = (cm.youtube_hidden_event_match(it["title"], "\n".join(it.get("lines") or []))
                           or cm.youtube_hidden_event_match(it["title"], it.get("description") or ""))
                    if hit:
                        hstats["desc_hits"] += 1
                        # 마감일·참여 조건은 매칭 조각이 아니라 설명란 전체에서 뽑는다(600자 밖 마감 포함)
                        exd = _yt_evidence_extra(hit, it.get("description") or "", today)
                        cdesc = parsers.youtube_video_candidate(it, today, "desc", hit)
                        if exd.get("deadline"):
                            cdesc["deadline"] = exd["deadline"]
                        cands.append(cdesc)
                        if not args.dry_run:
                            yt_scan_put(conn, vid, cid, it["published"], "event", "desc", hit,
                                        flags=exd.get("flags"), deadline=exd.get("deadline") or "")
                        continue
                    # 3단 대기열(최근 detail_days 일만) / 그보다 오래되면 설명란까지 본 것으로 기록
                    if age <= detail_days:
                        pending.append((it["published"] or "", it))
                    else:
                        if not args.dry_run:
                            yt_scan_put(conn, vid, cid, it["published"], "none", "", "")
                        hstats["scan_cached"] += 1
            # 게시물(/posts)은 요청 예산을 아끼려고 채널을 반으로 나눠 격일로 확인(홀/짝 day·index)
            want_posts = posts_all or ((idx + day) % 2 == 0)
            if want_posts:
                r2 = _yt_get(session, f"https://www.youtube.com/channel/{cid}/posts", {"hl": "ko", "gl": "KR"},
                             args, last_req, budget)
                if r2.status_code == 200:
                    posts_ok += 1
                    cands.extend(parsers.parse_youtube_posts(decode_body(r2), today, cname, cid))
            ok += 1
        except YTBudgetExceeded:
            break
        except Exception:
            fail += 1
            continue
    # 3단: 최신 영상부터 고정댓글 + 한국어 자막 확인(요청 상한 준수)
    if pending:
        pending.sort(key=lambda x: x[0], reverse=True)
        for _pub, it in pending:
            if budget["requests"] >= budget["max"] or detail_budget["used"] >= detail_budget["max"]:
                break
            hstats["detail_videos"] += 1
            before = budget["requests"]
            stage, hit, finished, extra = _yt_detail_probe(session, it, args, last_req, budget, detail_budget, today)
            hstats["detail_requests"] += budget["requests"] - before
            vid = it["video_id"]
            if stage and hit:
                hstats[stage + "_hits"] += 1
                cdet = parsers.youtube_video_candidate(it, today, stage, hit)
                if extra.get("flags"):
                    cdet["extra_flags"] = sorted(set(cdet.get("extra_flags") or []) | set(extra["flags"]))
                if extra.get("deadline"):
                    cdet["deadline"] = extra["deadline"]
                cands.append(cdet)
                if not args.dry_run:
                    yt_scan_put(conn, vid, it.get("channel_id") or "", it["published"], "event", stage, hit,
                                flags=extra.get("flags"), deadline=extra.get("deadline") or "")
            elif finished and not args.dry_run:
                # 완전히 확인한 영상만 '이벤트 없음'으로 기록 — 실패·예산 소진(미완료)은 다음 실행 재시도
                yt_scan_put(conn, vid, it.get("channel_id") or "", it["published"], "none", "", "")
            else:
                hstats["detail_retry"] += 1
    if watch.get("dirty") and not args.dry_run:
        save_youtube_channels(Path(args.youtube_channels), watch)
    stats = {"requests": budget["requests"] - start, "channels_total": len(channels), "channels_ok": ok,
             "channels_fail": fail, "rss_ok": rss_ok, "posts_ok": posts_ok, "resolved_handles": resolved,
             "yt_requests_total": budget["requests"], "yt_requests_max": budget["max"],
             "hidden_desc": hstats["desc_hits"], "hidden_comment": hstats["comment_hits"],
             "hidden_caption": hstats["caption_hits"], "hidden_cached": hstats["scan_cached"],
             "detail_videos": hstats["detail_videos"], "detail_requests": hstats["detail_requests"],
             "detail_retry": hstats["detail_retry"], "skipped_old": hstats["skipped_old"]}
    return cands, stats


def upsert_event_stats(conn, rec: dict, cand: dict, today_iso: str) -> None:
    """관측 경쟁률(공개 댓글 수 ÷ 당첨 인원) — HTTP로 실제 확인된 값만 저장(추정하지 않음)."""
    odds = cand.get("obs_odds")
    comments = cand.get("obs_comments")
    winners = cand.get("obs_winners") or rec.get("winner_count")
    if not odds and not (comments and winners):
        return
    try:
        odds = float(odds) if odds else (float(comments) / float(winners) if winners else None)
    except Exception:
        odds = None
    key = rec.get("fp_url") or ("t:" + (rec.get("title_norm") or ""))
    now = cm.now_kst().isoformat(timespec="seconds")
    conn.execute("""INSERT INTO event_stats(stat_key, url_key, title_norm, comments, winners, odds, source, updated_at,
                                                   agency_norm, platform)
                    VALUES(?,?,?,?,?,?,?,?,?,?)
                    ON CONFLICT(stat_key) DO UPDATE SET comments=excluded.comments, winners=excluded.winners,
                    odds=excluded.odds, source=excluded.source, updated_at=excluded.updated_at,
                    agency_norm=excluded.agency_norm, platform=excluded.platform""",
                 (key, rec.get("fp_url"), rec.get("title_norm"), comments, winners, odds,
                  cand.get("obs_source") or "한푼줍줍 집계", now, rec.get("agency_norm"), rec.get("platform")))


def run_collect(args) -> dict:
    today = datetime.date.fromisoformat(args.date) if args.date else cm.today_kst()
    today_iso = today.isoformat()
    t0 = time.time()
    db_path = Path(args.db)
    conn = connect(db_path)
    ensure_seeded(conn, today)

    src_list = SOURCES
    if args.sources:
        wanted = {x.strip() for x in args.sources.split(",") if x.strip()}
        src_list = [s for s in SOURCES if s["id"] in wanted]

    session = requests.Session()
    session.headers.update(HEADERS)
    last_req = [0.0]
    yt_budget = {"requests": 0, "max": int(getattr(args, "yt_max_requests", 400))}
    has_yt = any(s.get("kind") in ("youtube_search", "youtube_channels") for s in src_list)
    watch = (load_youtube_channels(Path(getattr(args, "youtube_channels", str(YOUTUBE_CHANNELS_DEFAULT))), conn=conn)
             if has_yt else None)
    total_fetched = 0
    total_new = 0
    total_dup = 0
    total_noise = 0
    src_stats = []
    new_records = []

    try:
        for src in src_list:
            st = {"id": src["id"], "name": src["name"], "ok": False, "status": None, "items": 0,
                  "new": 0, "dup": 0, "noise": 0, "error": "", "robots": ""}
            try:
                if src.get("kind") in ("youtube_search", "youtube_channels"):
                    # 유튜브 전용 경로: robots.txt(/results·/feeds/videos.xml Disallow) 예외를 source note 에 남기고
                    # 자체 요청 상한(yt_budget) 안에서 저빈도로 호출한다.
                    st["robots"] = src.get("robots_note", "")
                    if src["kind"] == "youtube_search":
                        cands, ystats = collect_youtube_search(session, src, today, args, last_req, yt_budget, watch)
                    else:
                        cands, ystats = collect_youtube_channels(session, src, today, args, last_req, yt_budget, watch, conn=conn)
                    st.update(ystats)
                    st["status"] = 200
                    st["ok"] = st.get("requests", 0) > 0
                    st["items"] = len(cands)
                    total_fetched += len(cands)
                    if not st["ok"]:
                        st["error"] = "yt_no_requests"
                else:
                    allowed, rnote = robots_allowed(conn, src["url"], session, args.timeout, args.delay, last_req)
                    st["robots"] = rnote
                    if not allowed:
                        st["error"] = "robots_disallow"
                        src_stats.append(st)
                        print(f"[skip] {src['id']}: {rnote}", flush=True)
                        continue
                    r = polite_get(session, src["url"], args.timeout, args.delay, last_req)
                    st["status"] = r.status_code
                    if r.status_code != 200:
                        st["error"] = f"http_{r.status_code}"
                        src_stats.append(st)
                        print(f"[fail] {src['id']}: HTTP {r.status_code}", flush=True)
                        continue
                    r.encoding = r.encoding or "utf-8"
                    text = decode_body(r)
                    parser_fn = getattr(parsers, src["parser"])
                    kwargs = dict(src.get("parser_kw") or {})
                    cands = parser_fn(text, today, **kwargs)
                    st["ok"] = True
                    st["items"] = len(cands)
                    total_fetched += len(cands)
                    # 상세 페이지 보강(원문 링크·마감일·경품): source.detail 이 있으면 상위 max건만 상세 HTML 1회씩 확인
                    detail = src.get("detail")
                    if detail and cands:
                        d_ok = 0
                        for cand in cands[: int(detail.get("max", 20))]:
                            did = cand.get("detail_id")
                            if not did:
                                continue
                            durl = detail["url_tmpl"].format(id=did)
                            allowed_d, _rn = robots_allowed(conn, durl, session, args.timeout, args.delay, last_req)
                            if not allowed_d:
                                continue
                            try:
                                dr = polite_get(session, durl, args.timeout, args.delay, last_req,
                                                headers=detail.get("headers"))
                            except Exception:
                                continue
                            if dr.status_code != 200:
                                continue
                            upd = getattr(parsers, detail["parser"])(decode_body(dr), today) or {}
                            if upd.get("url") and cm.official_url_kind(upd["url"]) is not None:
                                cand["url"] = upd["url"]
                                cand["note"] = cm.clean((cand.get("note") or "") + " · 원문 링크 확인")
                                d_ok += 1
                            if upd.get("deadline"):
                                cand["deadline"] = upd["deadline"]
                            if upd.get("prize") and not cand.get("prize"):
                                cand["prize"] = upd["prize"]
                            if upd.get("announce") and not cand.get("announce"):
                                cand["announce"] = upd["announce"]
                            if upd.get("how") and not cand.get("how"):
                                cand["how"] = upd["how"]
                        st["detail_ok"] = d_ok
                for cand in cands:
                    rec = build_record(cand, src, today)
                    if not rec["title"]:
                        continue
                    if cand.get("obs_odds") or cand.get("obs_comments"):
                        if not args.dry_run:
                            upsert_event_stats(conn, rec, cand, today_iso)
                    dup, how, eid = find_duplicate(conn, rec, rec["ngram_hashes"])
                    if dup:
                        st["dup"] += 1
                        total_dup += 1
                        if eid:
                            if rec.get("noise_reason") and not args.dry_run:
                                # 이미 적재된 같은 항목도 노이즈면 공개 차단(다른 정상 이벤트는 건드리지 않음)
                                er = conn.execute(
                                    "SELECT agency,title,prize,deadline,method,url,flags FROM events WHERE id=?",
                                    (eid,)).fetchone()
                                if er and cm.noise_reason(er["agency"], er["title"], er["prize"], er["deadline"],
                                                          er["method"], er["url"], cm.flags_set(er["flags"])):
                                    conn.execute("UPDATE events SET public_ok=0 WHERE id=? AND public_ok=1", (eid,))
                            touch_existing(conn, eid, today_iso)
                    elif rec.get("noise_reason"):
                        # 노이즈는 신규 적재하지 않되 중복판정용으로 public_ok=0 으로만 기록(재수집 시 resurrect 방지)
                        st["noise"] += 1
                        total_noise += 1
                        if not args.dry_run:
                            store_new(conn, rec, today_iso, public_ok=0)
                    else:
                        st["new"] += 1
                        total_new += 1
                        if args.dry_run:
                            continue
                        eid2 = store_new(conn, rec, today_iso)
                        new_records.append((eid2, rec))
                if not args.dry_run:
                    conn.commit()
                if watch is not None and watch.get("pending_db") and not args.dry_run:
                    # 자동 발굴 채널을 seen_events.db(discovered_channels)에 영속화 — Actions 캐시와 함께 다음 실행으로 연결
                    flush_discovered_channels(conn, watch)
                extra = ""
                if src.get("kind") == "youtube_search":
                    extra = f" q={st.get('queries_ok')}/{st.get('queries_total')} req={st.get('requests')} +ch={len(st.get('added_channels') or [])}"
                elif src.get("kind") == "youtube_channels":
                    extra = (f" ch={st.get('channels_ok')}/{st.get('channels_total')} fail={st.get('channels_fail')}"
                             f" rss={st.get('rss_ok')} posts={st.get('posts_ok')} req={st.get('requests')}"
                             f" +desc={st.get('hidden_desc', 0)} +comment={st.get('hidden_comment', 0)}"
                             f" +cap={st.get('hidden_caption', 0)} cached={st.get('hidden_cached', 0)}"
                             f" detail={st.get('detail_videos', 0)}/{st.get('detail_requests', 0)}r")
                print(f"[ok] {src['id']}: items={st['items']} new={st['new']} dup={st['dup']} noise={st['noise']}{extra}", flush=True)
            except Exception as e:
                # 실패한 소스의 미완 트랜잭션이 다음 소스 commit에 섞이지 않도록 되돌린다.
                try:
                    conn.rollback()
                except Exception:
                    pass
                st["error"] = f"{type(e).__name__}: {str(e)[:160]}"
                print(f"[err] {src['id']}: {st['error']}", flush=True)
            src_stats.append(st)
    finally:
        try:
            session.close()
        except Exception:
            pass

    duration_ms = int((time.time() - t0) * 1000)
    ok = sum(1 for s in src_stats if s["ok"])
    fail = len(src_stats) - ok
    stats = {
        "date": today_iso, "run_at": cm.now_kst().isoformat(timespec="seconds"),
        "sources_total": len(src_stats), "sources_ok": ok, "sources_fail": fail,
        "fetched": total_fetched, "new": total_new, "dup": total_dup, "noise": total_noise,
        "duration_ms": duration_ms, "dry_run": bool(args.dry_run),
        "yt_requests": yt_budget["requests"], "yt_requests_max": yt_budget["max"],
        "sources": src_stats,
    }
    if not args.dry_run:
        conn.execute("""INSERT INTO runs(run_at, date, sources_ok, sources_fail, fetched, new_count, dup_count,
                        duration_ms, details) VALUES(?,?,?,?,?,?,?,?,?)""",
                     (stats["run_at"], today_iso, ok, fail, total_fetched, total_new, total_dup,
                      duration_ms, json.dumps(src_stats, ensure_ascii=False)))
        set_meta(conn, "last_run_at", stats["run_at"])
        conn.commit()
    conn.close()

    # public_events.json + delta + pending (수집 결과 반영)
    if not args.dry_run and not args.no_export and total_fetched > 0:
        import export_public
        ex = export_public.build_all(db_path=db_path, today=today, dist_dir=DIST_DIR,
                                     reports_dir=REPORTS_DIR, write_delta=True)
        stats["export"] = ex

    with open(HERE / "last_run_stats.json", "w", encoding="utf-8") as f:
        json.dump(stats, f, ensure_ascii=False, indent=1)
    print(f"[done] date={today_iso} sources {ok}/{len(src_stats)} ok · fetched={total_fetched} "
          f"new={total_new} dup={total_dup} noise={total_noise} · {duration_ms/1000:.1f}s", flush=True)
    return stats


def main():
    ap = argparse.ArgumentParser(description="이벤트 0토큰 수집·중복제거 파이프라인")
    ap.add_argument("--db", default=str(DEFAULT_DB))
    ap.add_argument("--date", default="", help="기준일 YYYY-MM-DD (기본: 오늘 KST)")
    ap.add_argument("--delay", type=float, default=2.0, help="요청 간 최소 간격(초)")
    ap.add_argument("--timeout", type=float, default=25.0)
    ap.add_argument("--sources", default="", help="쉼표로 소스 id 제한")
    ap.add_argument("--repair-db", action="store_true", help="DB 1회성 정리(mojibake 삭제·winners0·금지문자·ngram 재구축·notes 재시드)")
    ap.add_argument("--youtube-channels", default=str(YOUTUBE_CHANNELS_DEFAULT), help="유튜브 채널 와치리스트 JSON 경로")
    ap.add_argument("--yt-delay", type=float, default=0.6, help="유튜브 요청 간 최소 간격(초)")
    ap.add_argument("--yt-max-requests", type=int, default=520, help="유튜브 1회 실행 요청 상한(기본 520 = 검색 25 + 채널 RSS·게시물 + 숨은 이벤트 3단 스캔)")
    ap.add_argument("--yt-desc-days", type=int, default=14, help="숨은 이벤트 2단(설명란 · 추가 요청 0) 스캔 대상: 최근 N일 영상")
    ap.add_argument("--yt-detail-days", type=int, default=7, help="숨은 이벤트 3단(고정댓글·자동자막, 요청 발생) 스캔 대상: 최근 N일 영상")
    ap.add_argument("--yt-detail-max-requests", type=int, default=150, help="숨은 이벤트 3단(고정댓글·자막) 1회 실행 요청 상한(영상당 최대 3회)")
    ap.add_argument("--yt-posts-all", action="store_true", help="채널 게시물(/posts)을 격일 대신 매 실행 전 채널 확인")
    ap.add_argument("--yt-max-channels", type=int, default=220, help="와치리스트 자동 누적 상한")
    ap.add_argument("--yt-no-auto-add", action="store_true", help="검색 결과에서 와치리스트 자동 누적 안 함")
    ap.add_argument("--dry-run", action="store_true", help="DB에 쓰지 않고 수집·분류만")
    ap.add_argument("--no-export", action="store_true", help="public export 생략")
    args = ap.parse_args()

    if args.repair_db:
        conn = connect(Path(args.db))
        res = repair_db(conn)
        conn.close()
        print(json.dumps(res, ensure_ascii=False))
        return

    stats = run_collect(args)
    # 요약 1줄(토큰 절약용)
    bad = [s["id"] for s in stats["sources"] if not s["ok"]]
    print(json.dumps({"new": stats["new"], "dup": stats["dup"], "fetched": stats["fetched"],
                      "ok": stats["sources_ok"], "fail": bad}, ensure_ascii=False))


if __name__ == "__main__":
    main()
