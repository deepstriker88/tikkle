#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""공개용 클린 export — dist/public_events.json (단일 진실 공급원).

* 개인정보·내부 규정 0%: 개인 이름/전화/주소/계정/응모이력/제외 규정 문구는 넣지 않는다.
* 공식 원문 URL 이 확인된 객관적 사실 메타데이터만 수록(집계 사이트 URL 전용 건은 제외 →
  reports/private_pending_urls.json 에 참고용으로만 기록).
* 공공기관·기관 이벤트 '자체'는 객관적 공개 이벤트이므로 agency/title/prize 사실 필드에 한해 허용하되,
  내부 제외 사유·규정 문구는 절대 넣지 않는다(뒤에서 assert).
* 금지 문자열 자동 검사(public_denylist.json): 히트 시 해당 항목을 자동 제외/정제하고,
  최종 산출물 전체에 대해 assert(0건) 를 수행한다.
* reports/event_delta_YYYY-MM-DD.json / .md : 그날 신규분(공개와 동일 스키마) + 10줄 요약.
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import sqlite3
import sys
import tempfile
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import common as cm  # noqa: E402

WORKSPACE = HERE.parents[1]
DEFAULT_DB = HERE / "seen_events.db"
DIST_DIR = HERE / "dist"
REPORTS_DIR = WORKSPACE / "reports"
DENYLIST_PATH = HERE / "public_denylist.json"

PLATFORMS = ("instagram", "youtube", "blog", "survey")
PLATFORM_ANNOUNCE = {
    "instagram": "해당 인스타 게시물·DM/댓글",
    "youtube": "유튜브 커뮤니티·고정댓글",
    "blog": "블로그 댓글 답글·쪽지·이메일",
    "survey": "기관 공지·이메일",
}
ORG_ALLOWED_FIELDS = cm.ORG_ALLOWED_FIELDS
Deny = cm.Deny
DENY = Deny(DENYLIST_PATH)


def atomic_write_text(path: Path | str, text: str) -> None:
    """같은 디렉터리의 임시 파일에 쓰고 os.replace 로 원자적 교체(반쪽 파일 방지)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _method_clean(s) -> str:
    t = cm.sanitize_text(s or "", 160)
    t = t.replace("✓", "").replace("✗", "")
    # seed(대장) 유래 개인 응모 이력 문구까지 방어적으로 한 번 더 제거
    t = DENY.strip_from(t, include_org=True)
    t = cm.sanitize_text(t, 160)
    return re.sub(r"\s+", " ", t).strip(" ·|/-—")


def row_to_public(row: sqlite3.Row, today: datetime.date) -> dict:
    deadline = row["deadline"] or None
    dd = cm.dday_of(deadline, today) if deadline else None
    ann = row["announce_date"] or None
    flags = []
    try:
        flags = json.loads(row["flags"] or "[]")
    except Exception:
        flags = []
    platform = row["platform"] if row["platform"] in PLATFORMS else "survey"
    is_over = row["is_over_50k"]
    is_over_bool = None if is_over is None else bool(is_over)
    wc = row["winner_count"]
    if wc is not None:
        try:
            wc = int(wc)
        except Exception:
            wc = None
        wc = cm.sanitize_winner_count(wc)
    agency = DENY.strip_from(cm.sanitize_text(cm.clean_agency(row["agency"], row["title"]) or "", 80))
    title = DENY.strip_from(cm.sanitize_text(row["title"] or "", 120))
    prize = DENY.strip_from(cm.sanitize_text(row["prize"] or "", 120))
    if not title:
        return {}
    ann_channel = DENY.strip_from(cm.sanitize_text(row["announce_channel"] or "", 60), include_org=True) \
        or PLATFORM_ANNOUNCE[platform]
    item = {
        "id": row["uid"],
        "platform": platform,
        "agency": agency or None,
        "title": title,
        "prize": prize or None,
        "winner_count": wc,
        "deadline": deadline,
        "d_day": dd,
        "announcement_date": ann,
        "announcement_channel": ann_channel,
        "method_summary": _method_clean(row["method"]),
        "is_over_50k": is_over_bool,
        "requires_login": ("login" in flags),
        "requires_tag": ("tag" in flags),
        "requires_story": ("story" in flags),
        "requires_fee": ("fee" in flags),
        "region_limit": DENY.strip_from(row["region_limit"] or "", include_org=True) or None,
        "official_url": row["url"],
        "updated_at": row["updated_at"] or cm.now_kst().isoformat(timespec="seconds"),
    }
    return item


def _fmt_odds(odds: float) -> str:
    if odds >= 10:
        return "~1:" + f"{round(odds):,}"
    return "~1:" + f"{odds:.1f}".rstrip("0").rstrip(".")


def _pick_title_stat(item: dict, ukey: str, rows: list) -> dict | None:
    """제목 기반 통계 폴백 — 같은 이벤트임이 확인될 때만. 동명 타 이벤트 경쟁률 혼입 금지.

    * 통계 행에 비어 있지 않은 url_key 가 있고 이벤트 url_key 와 다르면 다른 이벤트 → 폴백 금지.
    * 같은 agency(norm) + 같은 platform 이 기록된 행만 허용(구버전 행처럼 불명이면 보수적으로 제외).
    """
    item_org = cm.norm_org(item.get("agency") or "")
    item_plat = item.get("platform") or ""
    for st in rows or []:
        st_key = (st.get("url_key") or "").strip()
        if st_key and st_key != ukey:
            continue
        if not item_org or (st.get("agency_norm") or "") != item_org:
            continue
        if not item_plat or (st.get("platform") or "") != item_plat:
            continue
        return st
    return None


def enrich_competition(item: dict, by_key: dict, by_title: dict) -> None:
    """관측 경쟁률(공개 댓글 수 ÷ 당첨 인원) — HTTP로 확인된 값만. 없으면 필드 null(추정 금지)."""
    item["participants"] = None
    item["competition"] = None
    item["competition_source"] = None
    ukey = cm.url_key(item.get("official_url") or "") or ""
    st = by_key.get(ukey) if ukey else None
    if st is None:
        rows = by_title.get(cm.norm_title(item.get("title") or "")) or []
        if isinstance(rows, dict):  # 구 호출부 호환(단일 dict)
            rows = [rows]
        st = _pick_title_stat(item, ukey, rows)
    if not st:
        return
    comments = st["comments"]
    winners = item.get("winner_count") or st["winners"]
    odds = st["odds"]
    if not odds and comments and winners:
        try:
            odds = float(comments) / float(winners)
        except Exception:
            odds = None
    if not odds or float(odds) <= 0:
        return
    item["participants"] = int(comments) if comments else None
    item["competition"] = _fmt_odds(float(odds))
    item["competition_source"] = st["source"] or "집계"


def build_items(conn: sqlite3.Connection, today: datetime.date):
    rows = conn.execute("SELECT * FROM events WHERE public_ok=1 ORDER BY id").fetchall()
    items = []
    seen_ids, seen_urls = set(), set()
    dropped = {"expired": 0, "banned": 0, "no_official_url": 0, "bad": 0, "noise": 0,
               "mojibake": 0, "past_year": 0, "dup_title": 0, "dup_url": 0, "bad_deadline": 0}
    # 관측 경쟁률(event_stats) 로드 — 테이블이 없으면 빈 맵
    stats_by_key, stats_by_title = {}, {}
    try:
        for sr in conn.execute("SELECT * FROM event_stats").fetchall():
            row = {k: sr[k] for k in sr.keys()}
            if row.get("url_key"):
                stats_by_key[row["url_key"]] = row
            if row.get("title_norm"):
                # 같은 제목 통계가 여러 건일 수 있어 리스트로 보관(첫 행만 남기는 덮어쓰기 방지)
                stats_by_title.setdefault(row["title_norm"], []).append(row)
    except Exception:
        pass
    pending = []
    now_iso = cm.now_kst().isoformat(timespec="seconds")
    seen_title_keys = set()
    for row in rows:
        # 노이즈 게이트(무경품 행정설문·뉴스 오탐·마감미표기 저품질) — DB에 이미 있어도 공개 제외
        if cm.noise_reason(row["agency"], row["title"], row["prize"], row["deadline"],
                           row["method"], row["url"], row["flags"]):
            dropped["noise"] += 1
            continue
        # 깨진 인코딩(mojibake)·과거 연도 제목 자동 차단
        if any(cm.looks_mojibake(row[k]) for k in ("title", "agency", "prize")):
            dropped["mojibake"] += 1
            continue
        if cm.past_year_reason(row["title"], today):
            dropped["past_year"] += 1
            continue
        dl = row["deadline"] or ""
        if dl:
            d = cm.to_date(dl)
            if d and d < today:
                dropped["expired"] += 1
                continue
            if d and d.year > today.year + 1:
                dropped["bad_deadline"] += 1
                continue
        url = row["url"] or ""
        if not url or cm.official_url_kind(url) is None:
            dropped["no_official_url"] += 1
            p_item = {
                "id": row["uid"], "platform": row["platform"],
                "agency": DENY.strip_from(cm.sanitize_text(row["agency"] or "", 60)),
                "title": DENY.strip_from(cm.sanitize_text(row["title"] or "", 100)),
                "prize": DENY.strip_from(cm.sanitize_text(row["prize"] or "", 80)),
                "deadline": dl or None, "source_site": row["source_site"] or "", "url": url,
                "updated_at": now_iso,
            }
            if not DENY.item_violations(p_item) and not any(
                    w in json.dumps(p_item, ensure_ascii=False)
                    for w in DENY.personal + DENY.internal):
                pending.append(p_item)
            continue
        item = row_to_public(row, today)
        if not item:
            dropped["bad"] += 1
            continue
        if DENY.item_violations(item):
            dropped["banned"] += 1
            continue
        ukey = cm.url_key(item["official_url"]) or item["official_url"]
        tkey = (item["platform"], cm.norm_org(item.get("agency") or ""), cm.norm_title(item.get("title") or ""))
        enrich_competition(item, stats_by_key, stats_by_title)
        if item["id"] in seen_ids or item["official_url"] in seen_urls or ukey in seen_urls:
            dropped["dup_url"] += 1
            continue
        # 제목 중복 제거는 의미 있는 길이(정규화 12자 이상)만 — '키보드'·'공구' 같은 짧은 대장 시드 제목은 서로 다른 이벤트
        if tkey[1] and len(tkey[2]) >= 12 and tkey in seen_title_keys:
            dropped["dup_title"] += 1
            continue
        seen_ids.add(item["id"])
        seen_urls.add(item["official_url"])
        seen_urls.add(ukey)
        seen_title_keys.add(tkey)
        items.append(item)
    items.sort(key=lambda x: (x["deadline"] or "9999-99-99", x["platform"], x["agency"] or "", x["title"]))
    return items, pending, dropped


def assert_clean(text: str, items: list[dict], label: str) -> None:
    """1) 원문 텍스트에서 개인/내부 문자열·전화·이메일 0건  2) 구조화 검사(org_terms는 agency/title/prize만 허용)
    3) 모든 official_url 이 공식 원문 정책 통과."""
    hits = []
    masked = DENY._mask(text)
    for w in DENY.personal + DENY.internal:
        if w in masked:
            hits.append(f"literal:{w}")
    for rx in DENY.regexes:
        for m in rx.finditer(masked):
            hits.append(f"regex:{m.group(0)[:40]}")
    for it in items:
        hits += DENY.item_violations(it)
        kind = cm.official_url_kind(it.get("official_url") or "")
        if kind is None:
            hits.append(f"url_non_official:{it.get('official_url')}")
    if hits:
        raise AssertionError(f"[{label}] 공개 export 검증 실패: {sorted(set(hits))[:20]}")


def _delta_md(date: str, items: list[dict], run_stats: dict | None, pending_n: int) -> str:
    n = len(items)
    plats = Counter(x["platform"] for x in items)
    dd = Counter()
    for x in items:
        d = x.get("d_day")
        if d is None:
            dd["미표기"] += 1
        elif d <= 0:
            dd["D-0"] += 1
        elif d == 1:
            dd["D-1"] += 1
        elif d == 2:
            dd["D-2"] += 1
        else:
            dd["D-3+"] += 1
    feats = Counter()
    for x in items:
        if x["requires_login"]:
            feats["로그인"] += 1
        if x["requires_tag"]:
            feats["태그"] += 1
        if x["requires_story"]:
            feats["스토리"] += 1
        if x["requires_fee"]:
            feats["유료·구매"] += 1
        if x["is_over_50k"] is True:
            feats["5만원초과"] += 1
    imminent = [x for x in items if x.get("d_day") is not None and x["d_day"] <= 1][:4]
    imm = " / ".join(
        f"{(x['agency'] or '')[:10]} {x['title'][:24]}({x['deadline'][5:] if x['deadline'] else ''})".strip() for x in imminent
    )[:200] or "없음"
    if run_stats:
        src_line = f"소스 {run_stats.get('sources_ok')}/{run_stats.get('sources_total')} OK"
        if run_stats.get("sources_fail"):
            bad = [s["id"] for s in run_stats.get("sources", []) if not s.get("ok")]
            src_line += f" (실패:{','.join(bad)})"
        run_line = (f"첫 실행 {run_stats.get('run_at')} · fetched {run_stats.get('fetched')} · "
                    f"new {run_stats.get('new')} · dup {run_stats.get('dup')} · "
                    f"{run_stats.get('duration_ms', 0)/1000:.1f}s · 당일 실행 {run_stats.get('runs', 1)}회 · "
                    f"브라우저 0 · LLM토큰 0")
    else:
        src_line = "소스: (이번 실행 기록 없음)"
        run_line = f"생성 {cm.now_kst().isoformat(timespec='seconds')} · 브라우저 0 · LLM토큰 0"
    lines = [
        f"# 이벤트 델타 {date} — 신규 {n}건 (공개 메타데이터 전용, 개인정보 0)",
        f"- 플랫폼: instagram {plats.get('instagram',0)} · youtube {plats.get('youtube',0)} · "
        f"blog {plats.get('blog',0)} · survey {plats.get('survey',0)}",
        f"- 임박: D-0 {dd.get('D-0',0)} · D-1 {dd.get('D-1',0)} · D-2 {dd.get('D-2',0)} · "
        f"D-3+ {dd.get('D-3+',0)} · 미표기 {dd.get('미표기',0)}",
        f"- 조건플래그: 로그인 {feats.get('로그인',0)} · 태그 {feats.get('태그',0)} · "
        f"스토리 {feats.get('스토리',0)} · 유료·구매 {feats.get('유료·구매',0)} · 5만원초과 {feats.get('5만원초과',0)}",
        f"- D-1 이내: {imm}",
        f"- {src_line} · 집계URL전용(비공개 보류) {pending_n}건",
        f"- {run_line}",
        "- 산출: scripts/event_pipeline/dist/public_events.json · reports/event_delta_%s.json" % date,
    ]
    return "\n".join(lines) + "\n"


def build_all(db_path: Path | str = DEFAULT_DB, today: datetime.date | None = None,
              dist_dir: Path | str = DIST_DIR, reports_dir: Path | str = REPORTS_DIR,
              write_delta: bool = True, min_items: int = 300) -> dict:
    today = today or cm.today_kst()
    date = today.isoformat()
    db_path = Path(db_path)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    dist_dir = Path(dist_dir)
    reports_dir = Path(reports_dir)
    dist_dir.mkdir(parents=True, exist_ok=True)
    reports_dir.mkdir(parents=True, exist_ok=True)

    items, pending, dropped = build_items(conn, today)

    out_path = dist_dir / "public_events.json"
    body = json.dumps(items, ensure_ascii=False, indent=1)
    assert_clean(body, items, "public_events.json")
    # 가드: 빈/급감 JSON 으로 사이트를 덮어쓰지 않는다(최소 건수 + 직전 대비 50% 미만이면 중단).
    prev_n = 0
    if out_path.exists():
        try:
            prev_n = len(json.loads(out_path.read_text(encoding="utf-8")))
        except Exception:
            prev_n = 0
    MIN_PUBLIC_ITEMS = int(min_items)
    if len(items) < MIN_PUBLIC_ITEMS or (prev_n >= MIN_PUBLIC_ITEMS and len(items) < int(prev_n * 0.5)):
        raise AssertionError(
            f"[guard] public_events.json {len(items)}건 < 최소 {MIN_PUBLIC_ITEMS}건/직전 {prev_n}건의 50% — 덮어쓰기 중단")
    atomic_write_text(out_path, body)

    # 그날 신규분 (first_seen == date) — 공개와 동일 스키마
    new_rows = conn.execute("SELECT * FROM events WHERE first_seen=? AND public_ok=1 ORDER BY id", (date,)).fetchall()
    new_items = []
    for r in new_rows:
        if cm.noise_reason(r["agency"], r["title"], r["prize"], r["deadline"],
                           r["method"], r["url"], r["flags"]):
            continue
        dl = r["deadline"] or ""
        if dl:
            d = cm.to_date(dl)
            if d and d < today:
                continue
        it = row_to_public(r, today)
        if not it or cm.official_url_kind(it["official_url"]) is None or DENY.item_violations(it):
            continue
        new_items.append(it)
    new_items.sort(key=lambda x: (x["deadline"] or "9999-99-99", x["platform"], x["title"]))

    run_row = conn.execute("SELECT * FROM runs WHERE date=? ORDER BY id ASC LIMIT 1", (date,)).fetchone()
    n_runs = conn.execute("SELECT COUNT(*) FROM runs WHERE date=?", (date,)).fetchone()[0]
    run_stats = None
    if run_row is not None:
        try:
            run_stats = {
                "run_at": run_row["run_at"], "sources_ok": run_row["sources_ok"],
                "sources_fail": run_row["sources_fail"], "fetched": run_row["fetched"],
                "new": run_row["new_count"], "dup": run_row["dup_count"],
                "duration_ms": run_row["duration_ms"], "runs": n_runs,
                "sources": json.loads(run_row["details"] or "[]"),
                "sources_total": run_row["sources_ok"] + run_row["sources_fail"],
            }
        except Exception:
            run_stats = None

    delta_path = reports_dir / f"event_delta_{date}.json"
    delta_doc = {"date": date, "count": len(new_items), "events": new_items}
    delta_body = json.dumps(delta_doc, ensure_ascii=False, indent=1)
    assert_clean(delta_body, new_items, delta_path.name)
    atomic_write_text(delta_path, delta_body)

    md_path = reports_dir / f"event_delta_{date}.md"
    md_text = _delta_md(date, new_items, run_stats, len(pending))
    # md 요약은 공개 데이터만으로 생성됨(별도 검사 — 예외 문구는 마스킹 후 검사)
    masked_md = DENY._mask(md_text)
    for w in DENY.personal + DENY.internal:
        if w in masked_md:
            masked_md = masked_md.replace(w, "")
    md_text = DENY._unmask(masked_md)
    atomic_write_text(md_path, md_text)

    pending_path = reports_dir / "private_pending_urls.json"
    pending_doc = {"updated_at": cm.now_kst().isoformat(timespec="seconds"),
                   "count": len(pending),
                   "note": "집계 사이트 URL만 있어 public_events.json 에서 제외한 참고용 목록",
                   "events": pending}
    atomic_write_text(pending_path, json.dumps(pending_doc, ensure_ascii=False, indent=1))

    summary = {
        "date": date, "public_events": len(items), "delta_count": len(new_items),
        "pending_agg_only": len(pending), "dropped": dropped,
        "public_path": str(out_path), "delta_path": str(delta_path), "md_path": str(md_path),
    }
    conn.close()
    return summary


def main():
    ap = argparse.ArgumentParser(description="공개용 클린 export (public_events.json)")
    ap.add_argument("--db", default=str(DEFAULT_DB))
    ap.add_argument("--out-dir", default=str(DIST_DIR))
    ap.add_argument("--reports-dir", default=str(REPORTS_DIR))
    ap.add_argument("--date", default="")
    args = ap.parse_args()
    today = datetime.date.fromisoformat(args.date) if args.date else cm.today_kst()
    res = build_all(db_path=args.db, today=today, dist_dir=args.out_dir, reports_dir=args.reports_dir)
    print(json.dumps(res, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
