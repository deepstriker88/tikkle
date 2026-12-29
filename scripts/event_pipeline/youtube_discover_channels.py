#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""유튜브 와치리스트(youtube_channels.json) 후보 발굴 — HTTP HTML 파싱만(브라우저 0 · LLM 토큰 0).

* 카테고리별 키워드로 YouTube 검색 결과 HTML(ytInitialData)을 읽어 채널(UC…·핸들)을 모은다.
* 상위 후보는 채널 페이지 HTML을 1회씩 열어 externalId(채널 ID)·핸들·구독자 표기를 실제 HTML로 확인한 뒤에만 확정한다.
* 확인된 채널만 youtube_channels.json 에 병합한다(기존 항목은 유지, 새 채널은 append).

실행:  python3 scripts/event_pipeline/youtube_discover_channels.py [--top-per-group 14] [--delay 1.5]
"""
from __future__ import annotations

import argparse
import datetime
import json
import re
import sys
import time
import urllib.parse
from pathlib import Path

import requests

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

UA = "tikkle-collector/1.0 (+https://github.com/deepstriker88/tikkle/issues)"
HEADERS = {"User-Agent": UA, "Accept-Language": "ko-KR,ko;q=0.9,en;q=0.4", "Accept": "*/*"}

# 카테고리별 발굴 검색어 (발굴용 1회성 — 일일 수집 키워드는 sources.py 의 YOUTUBE_QUERIES)
DISCOVERY_QUERIES = {
    "공구": [
        "전동공구 추천", "수공구 추천", "공구 리뷰", "임팩드릴 비교", "밀워키 공구",
        "디월트 공구", "공구 유튜버", "작업 공구 추천", "목공 공구", "공구 채널",
    ],
    "IT·가전": [
        "IT 리뷰", "가전 리뷰", "노트북 리뷰", "스마트폰 리뷰", "모니터 리뷰",
        "태블릿 리뷰", "스마트홈 리뷰", "IT 기기 추천", "테크 리뷰", "가전제품 추천",
    ],
    "데스크테리어": [
        "데스크테리어", "데스크 셋업", "모니터 암 추천", "책상 정리", "데스크테리어 투어",
        "데스크 조명", "장패드 추천", "데스크 셋업 투어",
    ],
    "커스텀키보드": [
        "커스텀 키보드", "키보드 리뷰", "키보드 빌드", "기계식 키보드 추천", "키캡 리뷰",
        "타건음", "키보드 조립",
    ],
    "생활테크": [
        "생활 테크", "생활용품 추천", "가성비 생활용품", "청소기 리뷰", "홈테크",
        "미니멀 데스크", "사무용품 추천",
    ],
    # ── 2026-12-29 확장 그룹 ──
    "캠핑": ["캠핑 장비 리뷰", "캠핑 유튜버", "차박 장비", "캠핑용품 추천", "등산 장비 리뷰"],
    "생활가전": ["생활가전 리뷰", "공기청정기 리뷰", "로봇청소기 리뷰", "정수기 리뷰", "건조기 리뷰"],
    "모바일": ["모바일 액세서리 리뷰", "아이폰 케이스 리뷰", "스마트워치 리뷰", "보조배터리 리뷰", "스마트폰 액세서리"],
    "PC조립": ["PC 조립", "컴퓨터 조립", "PC 견적", "그래픽카드 리뷰", "컴퓨터 리뷰"],
    "음향": ["헤드폰 리뷰", "이어폰 리뷰", "스피커 리뷰", "사운드바 리뷰", "오디오 리뷰"],
    "카메라": ["카메라 리뷰", "캠코더 리뷰", "액션캠 리뷰", "사진 장비 추천", "삼각대 리뷰"],
    "문구데스크": ["문구 추천", "다이어리 추천", "노트북 거치대", "모니터 받침대", "데스크 문구"],
}

ALL_QUERIES = dict(DISCOVERY_QUERIES)

# 대기업/브랜드 공식 채널(개인 채널 아님) 제외 휴리스틱
BRAND_NAME_RE = re.compile(r"공식|Official|official|코리아|Korea|주식회사|㈜|\(주\)|스토어|Store|몰\b")


def _yt_initial_data(text: str) -> dict | None:
    key = "var ytInitialData = "
    i = text.find(key)
    if i < 0:
        return None
    try:
        obj, _ = json.JSONDecoder().raw_decode(text, i + len(key))
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None


def _walk_key(obj, key: str):
    out = []
    stack = [obj]
    while stack:
        o = stack.pop()
        if isinstance(o, dict):
            if key in o:
                out.append(o[key])
            stack.extend(v for k, v in o.items() if k != key and isinstance(v, (dict, list)))
        elif isinstance(o, list):
            stack.extend(o)
    return out


def _runs_text(o) -> str:
    if not isinstance(o, dict):
        return str(o or "")
    if "runs" in o:
        return "".join(str(r.get("text", "")) for r in o.get("runs") or [])
    return str(o.get("simpleText") or "")


def _decode_handle(cb: str) -> str:
    cb = (cb or "").strip()
    if not cb:
        return ""
    m = re.match(r"^/@(.+)$", cb)
    if m:
        return "@" + urllib.parse.unquote(m.group(1))
    return cb


def search_channels(session, query: str, delay: float, last: list[float]):
    wait = delay - (time.time() - last[0])
    if wait > 0:
        time.sleep(wait)
    r = session.get("https://www.youtube.com/results",
                    params={"search_query": query, "sp": "EgIQAQ%3D%3D", "hl": "ko", "gl": "KR"}, timeout=25)
    last[0] = time.time()
    if r.status_code != 200:
        return []
    data = _yt_initial_data(r.text)
    if not data:
        return []
    out = []
    for v in _walk_key(data, "videoRenderer"):
        if not isinstance(v, dict):
            continue
        by = ((v.get("longBylineText") or v.get("ownerText") or {}).get("runs") or [{}])[0]
        be = (by.get("navigationEndpoint") or {}).get("browseEndpoint") or {}
        cid = be.get("browseId") or ""
        if not cid.startswith("UC"):
            continue
        out.append({
            "channel_id": cid,
            "handle": _decode_handle(be.get("canonicalBaseUrl") or ""),
            "name": str(by.get("text") or "").strip(),
            "title": _runs_text(v.get("title")),
        })
    return out


def channel_page_meta(session, channel_id: str, delay: float, last: list[float]) -> dict | None:
    wait = delay - (time.time() - last[0])
    if wait > 0:
        time.sleep(wait)
    r = session.get(f"https://www.youtube.com/channel/{channel_id}", params={"hl": "ko", "gl": "KR"}, timeout=25)
    last[0] = time.time()
    if r.status_code != 200:
        return None
    t = r.text
    m = re.search(r'"externalId":"(UC[\w-]{22})"', t)
    if not m or m.group(1) != channel_id:
        return None
    title = ""
    tm = re.search(r'<meta property="og:title" content="([^"]*)"', t)
    if tm:
        title = tm.group(1)
    handle = ""
    hm = re.search(r'"vanityChannelUrl":"http://www\.youtube\.com/(@[^"]+)"', t)
    if hm:
        handle = _decode_handle(hm.group(1))
    subs = ""
    sm = re.search(r'"content":"([0-9.,천만억]+)"[^{}]{0,200}?YTICON_OUTLINE_(?:PERSON|ACCOUNT|VIDEO)', t)
    if sm:
        subs = sm.group(1)
    desc = ""
    dm = re.search(r'<meta name="description" content="([^"]*)"', t)
    if dm:
        desc = dm.group(1)[:200]
    return {"channel_id": m.group(1), "title": title, "handle": handle, "subs": subs, "desc": desc}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--top-per-group", type=int, default=14)
    ap.add_argument("--delay", type=float, default=1.5)
    ap.add_argument("--out", default=str(HERE / "youtube_channels.json"))
    ap.add_argument("--groups", default="", help="쉼표로 카테고리 제한(예: 캠핑,음향)")
    args = ap.parse_args()

    if args.groups:
        want = {g.strip() for g in args.groups.split(",") if g.strip()}
        DISCOVERY_QUERIES.clear()
        DISCOVERY_QUERIES.update({k: v for k, v in ALL_QUERIES.items() if k in want})

    s = requests.Session()
    s.headers.update(HEADERS)
    last = [0.0]

    stats: dict[str, dict] = {}
    group_of_queries = {}
    for g, qs in DISCOVERY_QUERIES.items():
        for q in qs:
            group_of_queries[q] = g

    for g, qs in DISCOVERY_QUERIES.items():
        print(f"[discover] {g}: {len(qs)} queries", flush=True)
        for q in qs:
            res = search_channels(s, q, args.delay, last)
            for it in res:
                cid = it["channel_id"]
                st = stats.setdefault(cid, {"channel_id": cid, "handle": it["handle"], "name": it["name"],
                                            "count": 0, "groups": {}, "queries": set()})
                st["count"] += 1
                st["groups"][g] = st["groups"].get(g, 0) + 1
                if len(st["queries"]) < 30:
                    st["queries"].add(q)
                if not st["handle"] and it["handle"]:
                    st["handle"] = it["handle"]
                if not st["name"] and it["name"]:
                    st["name"] = it["name"]

    print(f"[discover] candidate channels={len(stats)}", flush=True)

    # 채널별 주 카테고리 배정
    picked: dict[str, list[dict]] = {g: [] for g in DISCOVERY_QUERIES}
    for cid, st in stats.items():
        st["main_group"] = max(st["groups"].items(), key=lambda kv: (kv[1], -list(DISCOVERY_QUERIES).index(kv[0])))[0]
        picked[st["main_group"]].append(st)

    # 이미 와치리스트에 있는 채널은 건너뛴다(재검증 요청 절약)
    existing_ids = set()
    out_path0 = Path(args.out)
    if out_path0.exists():
        try:
            old_doc = json.loads(out_path0.read_text(encoding="utf-8"))
            existing_ids = {c.get("channel_id") for c in old_doc.get("channels", []) if c.get("channel_id")}
        except Exception:
            existing_ids = set()
    selected = []
    used = set(existing_ids)
    for g in DISCOVERY_QUERIES:
        cand = sorted(picked[g], key=lambda x: (-x["count"], x["name"]))
        n = 0
        for st in cand:
            if st["channel_id"] in used:
                continue
            if BRAND_NAME_RE.search(st["name"] or ""):
                continue
            selected.append({"group": g, **st})
            used.add(st["channel_id"])
            n += 1
            if n >= args.top_per_group:
                break

    print(f"[discover] selected for verification: {len(selected)}", flush=True)
    verified = []
    for i, st in enumerate(selected, 1):
        meta = channel_page_meta(s, st["channel_id"], args.delay, last)
        if not meta:
            print(f"  [{i}/{len(selected)}] SKIP(unverified) {st['name']}", flush=True)
            continue
        verified.append({
            "channel_id": st["channel_id"],
            "handle": meta.get("handle") or st["handle"],
            "name": meta.get("title") or st["name"],
            "group": st["group"],
            "subs": meta.get("subs") or "",
            "auto": False,
            "added": datetime.date.today().isoformat(),
            "via": f"discover:{st['group']}",
        })
        print(f"  [{i}/{len(selected)}] OK {verified[-1]['name']} {verified[-1]['handle']} ({verified[-1]['subs']})", flush=True)

    out_path = Path(args.out)
    doc = {"_comment": "티끌모아 유튜브 와치리스트. channels 배열에 한 줄(handle 또는 channel_id)만 추가하면 다음 실행부터 매일 수집됩니다. group: 공구|IT·가전|데스크테리어|커스텀키보드|생활테크|자동수집|기타",
           "version": 1, "updated_at": datetime.datetime.now().isoformat(timespec="seconds"),
           "channels": []}
    existing = {}
    if out_path.exists():
        old = json.loads(out_path.read_text(encoding="utf-8"))
        for ch in old.get("channels", []):
            existing[ch.get("channel_id") or ch.get("handle")] = ch
    for ch in verified:
        key = ch["channel_id"]
        if key in existing:
            existing[key].update({k: v for k, v in ch.items() if v or k not in existing[key]})
        else:
            existing[key] = ch
    doc["channels"] = list(existing.values())
    out_path.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"[done] wrote {out_path} channels={len(doc['channels'])}", flush=True)


if __name__ == "__main__":
    main()
