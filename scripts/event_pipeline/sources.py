# -*- coding: utf-8 -*-
"""수집 소스 레지스트리 (모두 HTTP 200 검증 완료 · 브라우저 0회 · robots.txt 준수).

* 기존 피드 5개 (scripts/fetch_new_events.py 가 쓰던 JSON/HTML 피드)
* 기존 확장 스캔 10곳 (2026-12-26 신규 스캔 사이트)
* 이번 조사에서 추가 발굴한 2곳 (응모천국 유튜브·이벤트모아 유튜브 — JSON-LD ItemList)
"""

SOURCES = [
    # ── 기존 피드(JSON/HTML) 5 ────────────────────────────────
    {"id": "joopjoop", "name": "줍줍(joopjoop)", "url": "https://today-joopjoop-bsi.pages.dev/data/events.json",
     "parser": "parse_joopjoop", "kind": "json"},
    {"id": "ddalkak", "name": "딸깍(ddalkak)", "url": "https://ddalkak.work/events.json",
     "parser": "parse_ddalkak", "kind": "json"},
    {"id": "freeticket_json", "name": "프리티켓(JSON)", "url": "https://freeticket.co.kr/deals.json",
     "parser": "parse_freeticket_json", "kind": "json"},
    {"id": "nalmada", "name": "날마다.이벤트", "url": "https://event.nalmada.net/data/events.json",
     "parser": "parse_nalmada", "kind": "json"},
    {"id": "hanpun", "name": "한푼줍줍", "url": "https://hanpun.xyz/index.html",
     "parser": "parse_hanpun", "kind": "html"},
    # ── 기존 확장 스캔 10곳 ───────────────────────────────────
    {"id": "todayjupjup", "name": "오늘의 줍줍(todayjupjup)", "url": "https://todayjupjup.com/events.json",
     "parser": "parse_todayjupjup", "kind": "json"},
    {"id": "eventhouse_ig", "name": "이벤트하우스(인스타)", "url": "https://www.eventhouse.kr/sites/instagram.php",
     "parser": "parse_eventhouse", "kind": "html", "media_hint": "인스타이벤트", "parser_kw": {"media_hint": "인스타이벤트"}},
    {"id": "eventhouse_blog", "name": "이벤트하우스(블로그)", "url": "https://eventhouse.kr/sites/blog.php?category=10",
     "parser": "parse_eventhouse", "kind": "html", "media_hint": "블로그이벤트", "parser_kw": {"media_hint": "블로그이벤트"}},
    {"id": "modumoai", "name": "모두모아", "url": "https://modumoai.com/?f=today",
     "parser": "parse_modumoai", "kind": "html"},
    {"id": "freeticket_html", "name": "프리티켓(HTML)", "url": "https://freeticket.co.kr/",
     "parser": "parse_freeticket_html", "kind": "html"},
    {"id": "yoochane", "name": "혜택나침반", "url": "https://yoochane.kr/surveys/",
     "parser": "parse_yoochane", "kind": "html"},
    {"id": "eventro", "name": "이벤트로", "url": "https://eventro.kr/",
     "parser": "parse_eventro", "kind": "html"},
    {"id": "ssulbox", "name": "썰박스", "url": "https://ssulbox.com/events/",
     "parser": "parse_ssulbox", "kind": "html"},
    {"id": "rewardrank", "name": "리워드랭크", "url": "https://rewardrank.co.kr/events",
     "parser": "parse_rewardrank_html", "kind": "html", "note": "robots.txt /api/ Disallow → HTML JSON-LD만"},
    {"id": "jupda", "name": "오늘의 줍줍(jupda)", "url": "https://jupda.com/",
     "parser": "parse_jupda", "kind": "html"},
    # ── 신규 발굴 2곳 (2026-12-26 HTTP 200 검증) ──────────────
    {"id": "eungcheon", "name": "응모천국(유튜브)", "url": "https://eungcheon.com/youtube-events",
     "parser": "parse_eungcheon", "kind": "html"},
    {"id": "eventmoa", "name": "이벤트모아(유튜브)", "url": "https://eventmoa.net/p/youtube",
     "parser": "parse_eventmoa", "kind": "html"},
]

SOURCE_BY_ID = {s["id"]: s for s in SOURCES}
