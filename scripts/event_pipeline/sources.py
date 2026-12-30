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
    # ── 2026-12-29 Phase 2 발굴 소스 ──────────────────────────
    {"id": "events_kr", "name": "이벤트 코리아", "url": "https://events.kr/", "parser": "parse_events_kr", "kind": "html",
     "detail": {"url_tmpl": "https://events.kr/event.php?id={id}", "parser": "parse_events_kr_detail", "max": 20},
     "note": "목록 20건 + 상세 페이지에서 원문(official) 링크 확인(최대 20회)"},
    {"id": "benefitmadang", "name": "혜택마당", "url": "https://benefitmadang.com/s/event",
     "parser": "parse_benefitmadang", "kind": "html", "note": "JSON-LD ItemList 24건(집계 URL → pending)"},
    # ── 2026-12-30 쌀먹닷컴 경품정보 (0토큰 JSON API · robots 준수) ──────────
    #  * 목록: rest.ssalmuk.com/api/board/CATE_community225/list (JSON, 38건/페이지 · 1일 1회 1페이지만)
    #  * 상세: 같은 호스트 /detail?code=… — Content-Type: application/json 헤더가 없으면 415라 detail.headers로 지정.
    #    상세 JSON의 contentList 본문에서 [이벤트 바로가기] 원문 URL · [경품] · [마감] · [당첨 발표] · [참여 방법] 추출.
    #  * robots: ssalmuk.com robots.txt Allow / (Disallow는 /mypage·/login 등만) · rest.ssalmuk.com robots 404(규칙 없음 → 허용).
    #    html 상세 페이지는 JS 쿠키 확인 후 열리므로 우회하지 않고, 공개 JSON API만 저빈도(요청 간 2초)로 호출한다.
    {"id": "ssalmuk", "name": "쌀먹닷컴 경품정보",
     "url": "https://rest.ssalmuk.com/api/board/CATE_community225/list?pageIndex=1&recordCountPerPage=20",
     "parser": "parse_ssalmuk", "kind": "json",
     "detail": {"url_tmpl": "https://rest.ssalmuk.com/api/board/CATE_community225/detail?code={id}",
                "parser": "parse_ssalmuk_detail", "max": 38,
                "headers": {"Content-Type": "application/json; charset=utf-8"}},
     "note": "robots: ssalmuk.com Allow · rest.ssalmuk.com robots 404 → 허용 · 목록 1페이지 + 상세 최대 38건(요청 간 2초)"},
    # ── 유튜브 소규모 채널 이벤트 (2026-12-29 · 0토큰 HTTP) ─────────────────
    #  * youtube.com robots.txt 는 /results 와 /feeds/videos.xml 을 Disallow 로 둔다.
    #    사용자 지시(2026-12-29)로 키워드 검색 HTML·채널 RSS 를 1일 1회·저빈도(요청 간 1초·통합 상한 240회)로만 호출한다.
    #    (기존 17개 소스는 robots_allowed() 검사를 그대로 거친다 — 유튜브 두 소스만 자체 상한 경로를 쓴다.)
    {"id": "youtube_search", "name": "유튜브 키워드검색", "url": "https://www.youtube.com/results",
     "parser": "parse_youtube_search", "kind": "youtube_search",
     "parser_kw": {"queries": [
         "공구 이벤트", "공구 무료나눔", "구독자 이벤트", "팔로워 이벤트", "댓글 이벤트", "추첨 이벤트",
         "무료나눔", "데스크테리어 이벤트", "아이티 기기 이벤트", "모니터 나눔", "키보드 나눔", "공구함 나눔",
         "커스텀 키보드 이벤트", "IT 기기 나눔", "가전 이벤트",
         "캠핑 나눔", "가전 나눔", "PC 조립 이벤트", "스피커 나눔", "헤드폰 나눔",
         "카메라 나눔", "문구 이벤트", "태블릿 나눔", "스마트워치 이벤트", "기계식 키보드 나눔",
     ]},
     "robots_note": "youtube robots.txt /results Disallow — 2026-12-29 사용자 지시로 저빈도 HTTP 사용"},
    {"id": "youtube_channels", "name": "유튜브 채널 와치리스트", "url": "https://www.youtube.com/feeds/videos.xml",
     "parser": "parse_youtube_rss", "kind": "youtube_channels",
     "robots_note": "youtube robots.txt /feeds/videos.xml Disallow — 2026-12-29 사용자 지시로 저빈도 HTTP 사용(채널 RSS + 게시물 /posts HTML)"},
]

SOURCE_BY_ID = {s["id"]: s for s in SOURCES}
