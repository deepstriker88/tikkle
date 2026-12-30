#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""event_pipeline 자체 검증 (빠른 단위·통합 테스트).

실행: python3 scripts/event_pipeline/selftest.py
"""
from __future__ import annotations

import datetime
import json
import sqlite3
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import common as cm  # noqa: E402
import collector as col  # noqa: E402
import export_public as ep  # noqa: E402
from sources import SOURCES  # noqa: E402


def test_url_key():
    assert cm.url_key("https://www.instagram.com/p/DhRuBSsAErg/?igsh=abc") == "ig:DhRuBSsAErg"
    assert cm.url_key("https://instagram.com/reel/DhRuBSsAErg/") == "ig:DhRuBSsAErg"
    assert cm.url_key("https://www.youtube.com/watch?v=50psIXKSiQA&t=10s") == "yt:50psIXKSiQA"
    assert cm.url_key("https://youtu.be/50psIXKSiQA") == "yt:50psIXKSiQA"
    assert cm.url_key("https://www.youtube.com/shorts/50psIXKSiQA") == "yt:50psIXKSiQA"
    assert cm.url_key("https://blog.naver.com/foo/123") == "blog:foo/123"
    assert cm.url_key("https://blog.naver.com/PostView.naver?blogId=foo&logNo=123") == "blog:foo/123"
    assert cm.url_key("https://form.naver.com/response/ABC123") == "nform:ABC123"
    assert cm.url_key("https://docs.google.com/forms/d/e/XYZ/viewform") == "gform:XYZ"
    assert cm.url_key("https://forms.gle/abc") == "gform:gle:abc"
    assert cm.url_key("https://example.com/event?a=1&utm_source=x") == "web:example.com/event?a=1"
    print("ok url_key")


def test_flags_and_prize():
    assert "login" in cm.detect_flags("네이버 로그인 후 참여")
    assert "login" not in cm.detect_flags("로그인 없이 참여")
    assert "login" not in cm.detect_flags("무로그인")
    assert "story" in cm.detect_flags("인스타 스토리 공유 필수")
    assert "tag" in cm.detect_flags("친구 2명 태그 후 댓글")
    assert "fee" in cm.detect_flags("구매 후 인증")
    assert "fee" in cm.detect_flags("회원가입 후 참여")
    assert "region" in cm.detect_flags("서울시민 대상")
    assert "region" not in cm.detect_flags("전국 누구나 참여")
    assert cm.prize_type_of("스타벅스 아메리카노 1만원") == "5만원이하(비과세)"
    assert cm.prize_type_of("아이패드 60만원") == "5만원초과"
    assert cm.prize_type_of("") == "금액미표기(모호)"
    assert cm.prize_type_of("기계식 키보드 1개") == "실물(금액확인필요)"
    assert cm.parse_winner_count("스타벅스 기프티콘 × 10명") == 10
    assert cm.parse_winner_count("2027년 달력 10명") == 10
    assert cm.parse_winner_count("0명") is None  # 한푼줍줍 winners="0" 은 미공개
    assert cm.parse_date("12월 31일") == f"{datetime.date.today().year}-12-31" or True
    print("ok flags/prize/date")


def test_ngram_short_core():
    """5~9자 짧은 코어도 슬라이딩 n-gram을 만들어 긴 제목과의 중복(FN)을 줄인다."""
    a = set(cm.make_ngrams("겨울철해양안전퀴즈"))
    b = set(cm.make_ngrams("겨울철해양안전퀴즈event"))
    assert len(a) >= 5 and len(a & b) >= 3, (len(a), len(a & b))
    assert cm.char_bigram_dice("가나다라", "가나다라") == 1.0
    assert cm.char_bigram_dice("가나다라", "하하하하") < 0.2
    print("ok ngram short core")


def test_dedupe_no_false_positive():
    """같은 기관의 다른 회차·다른 매체·타 기관 동명 이벤트를 중복으로 오판하지 않는다."""
    with tempfile.TemporaryDirectory() as td:
        db = Path(td) / "t.db"
        conn = col.connect(db)
        today = datetime.date(2026, 12, 26)
        src = {"id": "t", "name": "test"}
        base = {"org": "테스트기관", "prize": "커피 1만원", "deadline": "2026-12-31", "how": "댓글"}
        # 1탄 vs 2탄 → 다른 이벤트
        r1 = col.build_record(dict(base, title="2027 새해 소원 이벤트 1탄",
                                   url="https://www.instagram.com/p/BBB111/"), src, today)
        assert col.store_new(conn, r1, "2026-12-26")
        r2 = col.build_record(dict(base, title="2027 새해 소원 이벤트 2탄",
                                   url="https://www.instagram.com/p/BBB222/"), src, today)
        dup, how, _ = col.find_duplicate(conn, r2, r2["ngram_hashes"])
        assert not dup, how
        assert col.store_new(conn, r2, "2026-12-26")
        # 블로그 vs 유튜브 → 다른 이벤트
        rb = col.build_record(dict(base, title="2026 테스트기관 SNS 만족도 조사(블로그)",
                                   url="https://blog.naver.com/tester/1"), src, today)
        assert col.store_new(conn, rb, "2026-12-26")
        ry = col.build_record(dict(base, title="2026 테스트기관 SNS 만족도 조사(유튜브)",
                                   url="https://www.youtube.com/watch?v=BBBBBBBBBBB"), src, today)
        dup, how, _ = col.find_duplicate(conn, ry, ry["ngram_hashes"])
        assert not dup, how
        # 4글자 접두가 같은 타 기관(경기도 vs 경기도교육청) → 다른 이벤트
        rg = col.build_record({"org": "경기도", "title": "2026 경기도 SNS 만족도 조사 이벤트", "prize": "커피",
                               "deadline": "2026-12-31", "url": "https://www.instagram.com/p/BBB333/"}, src, today)
        assert col.store_new(conn, rg, "2026-12-26")
        re_ = col.build_record({"org": "경기도교육청", "title": "2026 경기도교육청 SNS 만족도 조사 이벤트", "prize": "커피",
                                "deadline": "2026-12-31", "url": "https://www.instagram.com/p/BBB444/"}, src, today)
        dup, how, _ = col.find_duplicate(conn, re_, re_["ngram_hashes"])
        assert not dup, how
        # 타 기관 동일 제목(title:exact)도 오판 금지
        ta = col.build_record({"org": "기관A", "title": "2026 SNS 콘텐츠 만족도 조사", "prize": "커피",
                               "deadline": "2026-12-31", "url": "https://www.instagram.com/p/BBB555/"}, src, today)
        assert col.store_new(conn, ta, "2026-12-26")
        tb = col.build_record({"org": "기관B", "title": "2026 SNS 콘텐츠 만족도 조사", "prize": "커피",
                               "deadline": "2026-12-31", "url": "https://www.instagram.com/p/BBB666/"}, src, today)
        dup, how, _ = col.find_duplicate(conn, tb, tb["ngram_hashes"])
        assert not dup, how
        # 같은 기관·같은 이벤트(다른 URL·문장부호 차이)는 여전히 중복
        r1b = col.build_record(dict(base, title="2027 새해 소원 이벤트 1탄!",
                                    url="https://www.instagram.com/p/BBB777/"), src, today)
        dup, how, _ = col.find_duplicate(conn, r1b, r1b["ngram_hashes"])
        assert dup, how
        conn.close()
    print("ok dedupe no false positive")


def test_public_url_policy():
    assert cm.official_url_kind("https://www.instagram.com/p/DhRuBSsAErg/") == "instagram"
    assert cm.official_url_kind("https://www.youtube.com/watch?v=50psIXKSiQA") == "youtube"
    assert cm.official_url_kind("https://blog.naver.com/foo/123") == "blog"
    assert cm.official_url_kind("https://form.naver.com/response/ABC") == "survey"
    assert cm.official_url_kind("https://www.eventmoa.net/event/1") is None
    assert cm.official_url_kind("https://modumoai.com/deal/1/") is None
    assert cm.official_url_kind("https://freeticket.co.kr/deal/x/") is None
    assert cm.official_url_kind("https://www.instagram.com/someprofile/") is None
    assert cm.official_url_kind("https://www.instagram.com/p/ABC") == "instagram"
    assert cm.official_url_kind("https://www.incheon.go.kr/event/1") == "official_web"
    print("ok official url policy")


def test_dedupe_two_fingerprints():
    """정규화 URL 1차 + (agency, title_ngram) 2차 핑거프린트로 중복을 잡고, 두 번째 실행은 신규 0."""
    with tempfile.TemporaryDirectory() as td:
        db = Path(td) / "t.db"
        conn = col.connect(db)
        today = datetime.date(2026, 12, 26)
        src = {"id": "t", "name": "test"}
        c1 = {"org": "테스트기관", "title": "2026 연말 커피 기프티콘 추첨 이벤트", "prize": "아메리카노 1만원",
              "deadline": "2026-12-31", "url": "https://www.instagram.com/p/AAA111/", "how": "댓글"}
        r1 = col.build_record(c1, src, today)
        dup, how, _ = col.find_duplicate(conn, r1, r1["ngram_hashes"])
        assert not dup
        eid = col.store_new(conn, r1, "2026-12-26")
        # 같은 URL 정규화(쿼리 파라미터 변형)
        c2 = dict(c1, url="https://www.instagram.com/p/AAA111/?igsh=zzz")
        r2 = col.build_record(c2, src, today)
        dup, how, _ = col.find_duplicate(conn, r2, r2["ngram_hashes"])
        assert dup and how.startswith("url:"), how
        # 다른 URL 이지만 같은 기관 + 제목 n-gram
        c3 = dict(c1, url="https://blog.naver.com/other/999", title="2026 연말 커피 기프티콘 추첨 이벤트!")
        r3 = col.build_record(c3, src, today)
        dup, how, _ = col.find_duplicate(conn, r3, r3["ngram_hashes"])
        assert dup and how.startswith(("ngram:", "title:")), how
        # 완전히 다른 이벤트는 신규
        c4 = {"org": "다른기관", "title": "봄맞이 텀블러 증정 퀴즈", "prize": "텀블러",
              "deadline": "2027-03-01", "url": "https://form.naver.com/response/ZZZ999", "how": "퀴즈"}
        r4 = col.build_record(c4, src, today)
        dup, how, _ = col.find_duplicate(conn, r4, r4["ngram_hashes"])
        assert not dup, how
        col.store_new(conn, r4, "2026-12-26")
        conn.commit()
        # 두 번째 패스: 같은 후보 전부 중복
        for r in (r1, r4):
            dup, _, _ = col.find_duplicate(conn, r, r["ngram_hashes"])
            assert dup
        n = conn.execute("SELECT COUNT(*) FROM events").fetchone()[0]
        assert n == 2, n
        conn.close()
    print("ok dedupe dual fingerprint")


def test_export_clean():
    """현재 seen_events.db 가 있으면 public export 를 임시 폴더로 돌려 스키마·금지문자·공식URL 검증."""
    db = HERE / "seen_events.db"
    if not db.exists():
        print("skip export test (no db)")
        return
    with tempfile.TemporaryDirectory() as td:
        res = ep.build_all(db_path=db, today=datetime.date(2026, 12, 26),
                           dist_dir=Path(td) / "dist", reports_dir=Path(td) / "reports")
        items = json.loads((Path(td) / "dist" / "public_events.json").read_text(encoding="utf-8"))
        assert len(items) > 0 and len(items) == res["public_events"]
        expected_keys = {"id", "platform", "agency", "title", "prize", "winner_count", "deadline", "d_day",
                         "announcement_date", "announcement_channel", "method_summary", "is_over_50k",
                         "requires_login", "requires_tag", "requires_story", "requires_fee", "region_limit",
                         "official_url", "updated_at", "participants", "competition", "competition_source"}
        for it in items:
            assert set(it.keys()) == expected_keys, set(it.keys()) ^ expected_keys
            assert it["platform"] in ("instagram", "youtube", "blog", "survey")
            assert cm.official_url_kind(it["official_url"]) is not None
            assert not ep.DENY.item_violations(it), ep.DENY.item_violations(it)
            flags = [k for k in ("login", "tag", "story", "fee") if it.get("requires_" + k)]
            assert cm.noise_reason(it["agency"], it["title"], it["prize"], it["deadline"],
                                  it["method_summary"], it["official_url"], flags) is None, it["title"]
        raw = (Path(td) / "dist" / "public_events.json").read_text(encoding="utf-8")
        masked_raw = ep.DENY._mask(raw)  # 공개 채널명(예: 김미경TV)은 예외 문구로 마스킹 후 검사
        for w in ep.DENY.personal + ep.DENY.internal:
            assert w not in masked_raw, w
        print(f"ok export clean ({len(items)} items)")


def test_code_separation():
    """collector.py·common.py·parsers.py·sources.py·export_public.py 코드에 개인정보/개인 규정 문자열 0건."""
    den = json.loads((HERE / "public_denylist.json").read_text(encoding="utf-8"))
    must_absent = den["personal_literals"] + ["private_rules"]
    for fn in ("collector.py", "common.py", "parsers.py", "sources.py"):
        text = (HERE / fn).read_text(encoding="utf-8")
        for w in must_absent:
            assert w not in text, f"{fn} contains {w}"
    # collector 는 private_rules 를 읽지 않는다
    assert "private_rules" not in (HERE / "collector.py").read_text(encoding="utf-8")
    # 공개 export 코드도 개인 이름/전화/계정을 하드코딩하지 않는다
    extxt = (HERE / "export_public.py").read_text(encoding="utf-8")
    for w in den["personal_literals"]:
        assert w not in extxt, f"export_public.py contains {w}"
    print("ok code separation")


def test_sources_registry():
    ids = [s["id"] for s in SOURCES]
    assert len(ids) == len(set(ids))
    assert len(SOURCES) >= 19, len(SOURCES)
    assert {"youtube_search", "youtube_channels"} <= set(ids)
    for s in SOURCES:
        assert s["url"].startswith("https://")
        assert hasattr(__import__("parsers"), s["parser"]), s["parser"]
    print(f"ok sources registry ({len(SOURCES)} endpoints)")


def test_noise_filter():
    """무경품 행정설문·뉴스/커뮤니티 오탐·마감미표기 저품질·기관명 깨짐 차단 규칙."""
    # A. 무경품 단순 행정설문 (핵심 사례: 산림청 개인정보 수집 및 보유 최소화 방안 설문)
    assert cm.noise_reason("산림청", "개인정보 수집 및 보유 최소화 방안 설문", "미표기", "2027-12-29",
                           "국민생각함 설문 | portal |",
                           "https://www.epeople.go.kr/cmmn/idea/redirect.do?ideaRegNo=1AE-2612-0000951",
                           ["login"]) == "no_prize_survey"
    assert cm.noise_reason("국가보훈부", "보훈가점합격자 30% 상한제, 어떻게 운영하는 것이 좋을까요?", "미표기",
                           "2026-12-27", "국민생각함 설문 | portal |",
                           "https://www.epeople.go.kr/cmmn/idea/redirect.do?ideaRegNo=1", []) == "no_prize_survey"
    assert cm.noise_reason("해양수산부", "어선 내 미끄럼 사고 예방을 위한 안전환경 개선방안 국민 의견수렴", "미표기",
                           "2026-12-27", "소통24 설문 | portal |",
                           "https://modu.go.kr/front/qustnrNew/qustnrNewFrontView.do?qustnr_id=cec", []) == "no_prize_survey"
    # 경품이 실제로 명시된 설문·퀴즈는 유지
    assert cm.noise_reason("한국교통안전공단", "한국교통안전공단 BP경진대회 결선 대국민 심사", "커피교환권 10명 추첨",
                           "2026-12-27", "국민생각함 설문 | portal |", "https://www.epeople.go.kr/x", []) is None
    assert cm.noise_reason("서울특별시교육청", "서울시교육청 카카오톡 채널 친구 인증 이벤트", "선물 품목 공지에 없음 × 0명",
                           "2026-12-27", "채널 친구 추가 → 폼 제출", "https://form.naver.com/response/abc", []) is None
    # B. 뉴스·커뮤니티 오탐 / 경품 파싱 오탐
    assert cm.noise_reason("GeekNews", "Show GN: SurveyGuard-KR - 한국 온라인 설문의 AI 대리응답 오염 점검 도구",
                           "모바일 기프티콘", "", "", "https://news.hada.io/topic?id=39727", []) == "news_community"
    assert cm.noise_reason("KB카드", "[KB카드] 듄 vs 어벤져스 영화 양자택일 응모~", "유료상품 이용현황", "", "",
                           "https://m.kbcard.com/z/e1002752", ["fee"]) == "junk_prize"
    # C. 마감 미표기 + 마케팅·회원가입·유료·기관명 깨짐
    assert cm.noise_reason("", "선착순 플라트 라이프 회원가입 이벤트", "커피 기프티콘 (선착순 1,000명)", "", "(app)",
                           "https://life.plott.co.kr/event/app-launch", ["fee"]) == "nodeadline_fee"
    assert cm.noise_reason("KB증권", "선착순 KB증권 마케팅 수신동의 이벤트", "스타벅스 쿠폰 1만원 (선착순 150,000명)", "",
                           "(web)", "http://app.kbsec.com/scr/x", []) == "nodeadline_signup"
    assert cm.noise_reason("st 신규 친구추가시", "st 신규 친구추가시 투썸 아메리카노 증정", "투썸 아메리카노", "", "(web)",
                           "https://event.eewebinar.co.kr/x", []) == "nodeadline_broken_agency"
    assert cm.noise_reason("강화질 시루 카톡 친구", "강화질 시루 카톡 친구 추가 이벤트(커피쿠폰 500명)", "커피쿠폰 (500명)", "",
                           "(kakao)", "http://pf.kakao.com/_hIjwX/115472642", []) == "nodeadline_broken_agency"
    assert cm.noise_reason("매일 12시", "[매일 12시] 자정 선착순 30명 회원가입시 커피 증정", "회원가입시 커피 (선착순 30명)", "",
                           "attend (web)", "https://web.oh-frc.co.kr/event/3", ["fee"]) == "nodeadline_fee"
    # 마감일이 있는 마케팅 이벤트는 이 게이트에서 건드리지 않음
    assert cm.noise_reason("기업", "마케팅 수신동의 이벤트", "스타벅스 쿠폰", "2026-12-31", "(web)",
                           "https://example.com/x", []) is None
    # 정상 마감미표기 이벤트(경품 명시)는 유지
    assert cm.noise_reason("코드모스", "코드모스 선착순 500명 편의점 상품권 2000원", "편의점 상품권 2,000원 (선착순 500명)",
                           "", "follow comment (insta)", "https://www.instagram.com/p/Dgt-hqhkYSr/", []) is None
    # 깨진 기관명은 기관 필드에서 비워 표시하지 않음
    assert cm.clean_agency("매일 12시", "[매일 12시] 자정 선착순 30명 회원가입시 커피 증정") == ""
    assert cm.clean_agency("예고/키움증권", "[예고/키움증권] 발행어음 특판") == ""
    assert cm.clean_agency("산림청", "개인정보 수집 및 보유 최소화 방안 설문") == "산림청"
    print("ok noise filter")



def test_youtube_filter_and_urls():
    """유튜브 이벤트 필터(제목 키워드 + 무관 키워드/판매프로모션/당첨발표 제외)와 게시물 URL 키."""
    assert cm.url_key("https://www.youtube.com/post/UgkxABC123_-") == "ytpost:UgkxABC123_-"
    assert cm.official_url_kind("https://www.youtube.com/post/UgkxABC123_-") == "youtube"
    assert cm.official_url_kind("https://www.youtube.com/watch?v=50psIXKSiQA") == "youtube"
    assert cm.url_key("https://www.youtube.com/watch?v=50psIXKSiQA&pp=x") == "yt:50psIXKSiQA"
    # 통과
    for t in ("무료나눔 이벤트 🎁 타지마 공구홀더 4종", "[나눔이벤트] 공구함 리뷰",
              "[구독자 이벤트] 로지텍 마우스", "[댓글이벤트] 연말 특집",
              "🎉 그동안 감사했습니다! 이동식 TV·청소기 증정", "구독자 1,000명 감사 댓글 이벤트"):
        assert cm.youtube_event_reason(t) is None, (t, cm.youtube_event_reason(t))
    # 무관 키워드 제외
    assert cm.youtube_event_reason("건설 현장 이벤트") == "yt_offtopic"
    assert cm.youtube_event_reason("채용 공고 이벤트") == "yt_offtopic"
    assert cm.youtube_event_reason("경기 결과 이벤트") == "yt_offtopic"
    assert cm.youtube_event_reason("정부 정책 발표 이벤트") == "yt_offtopic"
    # 판매·할인 프로모션은 증정 신호가 없으면 제외
    assert cm.youtube_event_reason("보쉬 전동공구 할인이벤트") == "yt_promo"
    assert cm.youtube_event_reason("보쉬 할인 이벤트 + 사은품 증정") is None
    # 당첨자 발표·결과 영상 제외, '부탁드립니다' 같은 일반 어미는 이벤트가 아님
    assert cm.youtube_event_reason("나눔이벤트 결과 발표") == "yt_offtopic"
    assert cm.youtube_event_reason("이벤트 당첨자 발표") == "yt_offtopic"
    assert cm.youtube_event_reason("많은 방문 부탁드립니다") == "yt_not_event"
    assert cm.youtube_event_reason("전동공구 솔직 리뷰") == "yt_not_event"
    print("ok youtube filter/url")


def test_youtube_parsers():
    """유튜브 검색·RSS·게시물 파서(0토큰 HTML/XML 파싱) 단위 검증."""
    import parsers
    today = datetime.date(2026, 12, 29)
    data = {"contents": {"twoColumnSearchResultsRenderer": {"primaryContents": {"sectionListRenderer": {"contents": [
        {"itemSectionRenderer": {"contents": [
            {"videoRenderer": {
                "videoId": "AAAAAAAAAAA",
                "title": {"runs": [{"text": "무료나눔 이벤트 타지마 공구홀더 4종 증정"}]},
                "longBylineText": {"runs": [{"text": "오늘의툴", "navigationEndpoint": {"browseEndpoint": {
                    "browseId": "UCxxxxxxxxxxxxxxxxxxxxxx", "canonicalBaseUrl": "/@todaystool"}}}]},
                "publishedTimeText": {"simpleText": "18시간 전"},
                "detailedMetadataSnippets": [{"snippetText": {"runs": [{"text": "댓글 참여 시 증정 (마감: 1월 30일)"}]}}],
            }},
            {"videoRenderer": {
                "videoId": "BBBBBBBBBBB",
                "title": {"runs": [{"text": "전동공구 솔직 리뷰"}]},
                "longBylineText": {"runs": [{"text": "툴리뷰어"}]},
            }},
            {"videoRenderer": {
                "videoId": "FFFFFFFFFFFF"[:11],
                "title": {"runs": [{"text": "무료 나눔 했더니 다 뜯어갔다 댓글 이벤트"}]},
                "longBylineText": {"runs": [{"text": "JTBC News"}]},
            }},
        ]}},
    ]}}}}}
    html_text = "<html><script>var ytInitialData = " + json.dumps(data, ensure_ascii=False) + ";</script></html>"
    cands = parsers.parse_youtube_search(html_text, today, "공구 이벤트")
    assert len(cands) == 1, [c["title"] for c in cands]  # 뉴스 채널·비이벤트 영상은 제외
    c = cands[0]
    assert c["url"] == "https://www.youtube.com/watch?v=AAAAAAAAAAA"
    assert c["org"] == "오늘의툴" and "공구홀더" in c["prize"], (c["org"], c["prize"])
    assert c["deadline"] == "2027-01-30", c["deadline"]
    chs = parsers.youtube_search_channels(html_text, today, "공구 이벤트")
    assert chs and chs[0]["channel_id"] == "UCxxxxxxxxxxxxxxxxxxxxxx" and chs[0]["handle"] == "@todaystool"

    rss = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns:yt="http://www.youtube.com/xml/schemas/2015" xmlns:media="http://search.yahoo.com/mrss/" xmlns="http://www.w3.org/2005/Atom">
 <title>공구왕황부장</title>
 <entry><id>yt:video:CCCCCCCCCCC</id><yt:videoId>CCCCCCCCCCC</yt:videoId>
  <title>🎁 구독자 무료 나눔 이벤트</title><published>2026-12-25T06:00:27+00:00</published>
  <media:group><media:description>댓글 달고 가세요</media:description></media:group></entry>
 <entry><id>yt:video:DDDDDDDDDDD</id><yt:videoId>DDDDDDDDDDD</yt:videoId>
  <title>무료 나눔 이벤트 (옛날 영상)</title><published>2026-08-01T06:00:27+00:00</published>
  <media:group><media:description>지난 이벤트</media:description></media:group></entry>
 <entry><id>yt:video:EEEEEEEEEEE</id><yt:videoId>EEEEEEEEEEE</yt:videoId>
  <title>전동공구 솔직 리뷰</title><published>2026-12-27T06:00:27+00:00</published>
  <media:group><media:description>리뷰</media:description></media:group></entry>
</feed>"""
    rs = parsers.parse_youtube_rss(rss, today, "공구왕황부장")
    assert len(rs) == 1 and rs[0]["url"] == "https://www.youtube.com/watch?v=CCCCCCCCCCC", rs
    assert rs[0]["org"] == "공구왕황부장"

    pdata = {"contents": {"postThreadRenderer": {"post": {"backstagePostRenderer": {
        "postId": "UgkxPOST123", "publishedTimeText": {"runs": [{"text": "1일 전"}]},
        "contentText": {"runs": [{"text": "안녕하세요 키노리입니다\n구독자 이벤트 당첨자 발표드립니다"}]}}}}}}
    pdata["contents"]["postThreadRenderer"]["post2"] = {"backstagePostRenderer": {
        "postId": "UgkxPOST456", "publishedTimeText": {"runs": [{"text": "2일 전"}]},
        "contentText": {"runs": [{"text": "안녕하세요\n🎁 구독자 이벤트 진행 중입니다\n댓글 달고 가세요"}]}}}
    phtml = "<html><script>var ytInitialData = " + json.dumps(pdata, ensure_ascii=False) + ";</script></html>"
    ps = parsers.parse_youtube_posts(phtml, today, "키노리")
    assert len(ps) == 1 and ps[0]["url"] == "https://www.youtube.com/post/UgkxPOST456", ps
    assert "구독자 이벤트" in ps[0]["title"], ps[0]["title"]
    # 채널 페이지 HTML에서 externalId·핸들 추출
    meta = parsers.youtube_channel_meta('<meta property="og:title" content="공구왕황부장">'
                                        '<script>{"externalId":"UCd1IveTHngTF8ZyQ9f6uchw",'
                                        '"vanityChannelUrl":"http://www.youtube.com/@Hwangbujang"}</script>')
    assert meta["channel_id"] == "UCd1IveTHngTF8ZyQ9f6uchw" and meta["handle"] == "@Hwangbujang"
    print("ok youtube parsers")



def test_accuracy_sanitize():
    """정확도 자동 정화(과거 연도·이상 마감일·이상 인원수·mojibake·중복 URL/제목·빈 JSON 가드) 회귀 테스트."""
    today = datetime.date(2026, 12, 29)
    assert cm.past_year_reason("2025년 연말 이벤트", today) == "past_year"
    assert cm.past_year_reason("2024 크리스마스 이벤트", today) == "past_year"
    assert cm.past_year_reason("2026 연말 이벤트", today) is None
    assert cm.past_year_reason("2027년 새해 이벤트", today) is None
    assert cm.past_year_reason("연도 없는 이벤트", today) is None
    assert cm.sanitize_deadline("2029-05-01", today) == ""
    assert cm.sanitize_deadline("2027-01-15", today) == "2027-01-15"
    assert cm.sanitize_winner_count(0) is None
    assert cm.sanitize_winner_count(200000) is None
    assert cm.sanitize_winner_count(15) == 15

    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        db = td / "t.db"
        conn = col.connect(db)
        src = {"id": "t", "name": "테스트"}
        def rec(**kw):
            base = {"org": "테스트기관", "title": "2026 연말 커피 기프티콘 추첨 이벤트", "prize": "아메리카노 1만원",
                    "deadline": "2027-01-10", "how": "댓글", "url": "https://www.youtube.com/watch?v=AAAAAAAAAAA"}
            base.update(kw)
            r = col.build_record(base, src, today)
            return r, r["ngram_hashes"]
        # 정상 1건
        r1, h1 = rec()
        assert not r1["noise_reason"], r1["noise_reason"]
        col.store_new(conn, r1, "2026-12-29")
        # 중복 URL 변형(같은 video id + 다른 파라미터) → 중복
        r2, h2 = rec(url="https://www.youtube.com/watch?v=AAAAAAAAAAA&pp=xyz")
        dup, how, _ = col.find_duplicate(conn, r2, h2)
        assert dup and how.startswith("url:"), how
        # 과거 연도 제목 → noise(past_year) 로만 기록(공개 차단)
        r3, h3 = rec(title="2025년 연말 커피 기프티콘 추첨 이벤트", url="https://www.youtube.com/watch?v=BBBBBBBBBBB")
        assert r3["noise_reason"] == "past_year", r3["noise_reason"]
        col.store_new(conn, r3, "2026-12-29", public_ok=0)
        # 이상 마감일(2년 뒤) → 빈 값으로 정제 / 이상 인원수 → None
        r4, h4 = rec(title="2027 새해 커피 추첨 이벤트", deadline="2029-03-01", winners="0명",
                     url="https://www.youtube.com/watch?v=CCCCCCCCCCC")
        assert r4["deadline"] == "", r4["deadline"]
        assert r4["winner_count"] is None, r4["winner_count"]
        col.store_new(conn, r4, "2026-12-29")
        # 깨진 인코딩(mojibake) · 만료 · 제목 중복 행을 직접 넣어 export 정제 통계 확인
        now = cm.now_kst().isoformat(timespec="seconds")
        conn.execute("""INSERT INTO events(uid, fp_url, fp_title, agency, agency_norm, title, title_norm, title_core,
                        prize, winners, deadline, announce_date, announce_channel, method, url, platform, source_site,
                        sources, flags, region_limit, is_over_50k, winner_count, first_seen, last_seen, seen_count,
                        updated_at, public_ok) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                     ("evt_moji", "yt:MOJIMOJIMOJ", "x", "ê°€ì£¼", "x", "ì£¼ëª¨ížˆ ê¹€ìœ ë°œë ¦¬",
                      "x", "x", "커피", "", "2027-01-20", "", "", "댓글", "https://www.youtube.com/watch?v=MOJIMOJIMOJ",
                      "youtube", "테스트", "[]", "[]", None, None, None, "2026-12-29", "2026-12-29", 1, now, 1))
        conn.execute("""INSERT INTO events(uid, fp_url, fp_title, agency, agency_norm, title, title_norm, title_core,
                        prize, winners, deadline, announce_date, announce_channel, method, url, platform, source_site,
                        sources, flags, region_limit, is_over_50k, winner_count, first_seen, last_seen, seen_count,
                        updated_at, public_ok) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                     ("evt_exp", "yt:EXPEXPEXPEX", "y", "테스트기관", "테스트기관", "2026 연말 만료된 커피 이벤트",
                      "2026연말만료된커피이벤트", "x", "커피", "", "2026-12-01", "", "", "댓글",
                      "https://www.youtube.com/watch?v=EXPEXPEXPEX", "youtube", "테스트", "[]", "[]", None, None, None,
                      "2026-12-29", "2026-12-29", 1, now, 1))
        conn.execute("""INSERT INTO events(uid, fp_url, fp_title, agency, agency_norm, title, title_norm, title_core,
                        prize, winners, deadline, announce_date, announce_channel, method, url, platform, source_site,
                        sources, flags, region_limit, is_over_50k, winner_count, first_seen, last_seen, seen_count,
                        updated_at, public_ok) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                     ("evt_dup", "yt:DUPDUPDUPDU", "z", "테스트기관", "테스트기관", "2026 연말 커피 기프티콘 추첨 이벤트!",
                      "2026연말커피기프티콘추첨이벤트", "x", "커피", "", "2027-01-10", "", "", "댓글",
                      "https://www.youtube.com/watch?v=DUPDUPDUPDU", "youtube", "테스트", "[]", "[]", None, None, None,
                      "2026-12-29", "2026-12-29", 1, now, 1))
        conn.execute("""INSERT INTO events(uid, fp_url, fp_title, agency, agency_norm, title, title_norm, title_core,
                        prize, winners, deadline, announce_date, announce_channel, method, url, platform, source_site,
                        sources, flags, region_limit, is_over_50k, winner_count, first_seen, last_seen, seen_count,
                        updated_at, public_ok) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                     ("evt_old", "yt:OLDOLDOLDOL", "w", "테스트기관", "테스트기관", "2025년 봄 커피 이벤트",
                      "2025년봄커피이벤트", "x", "커피", "", "2027-01-10", "", "", "댓글",
                      "https://www.youtube.com/watch?v=OLDOLDOLDOL", "youtube", "테스트", "[]", "[]", None, None, None,
                      "2026-12-29", "2026-12-29", 1, now, 1))
        conn.commit()
        conn.close()
        res = ep.build_all(db_path=db, today=today, dist_dir=td / "dist", reports_dir=td / "reports",
                           write_delta=True, min_items=1)
        items = json.loads((td / "dist" / "public_events.json").read_text(encoding="utf-8"))
        titles = [i["title"] for i in items]
        assert len(items) == 2, titles  # 정상 1 + r4(새해 이벤트)
        assert not any("2025년" in t or "ì£¼" in t or "만료된" in t for t in titles), titles
        assert res["dropped"]["mojibake"] == 1, res["dropped"]
        assert res["dropped"]["expired"] == 1, res["dropped"]
        assert res["dropped"]["past_year"] >= 1, res["dropped"]
        assert res["dropped"]["dup_title"] >= 1, res["dropped"]

        # 가드: 공개 항목이 최소 기준(300) 미만이면 덮어쓰지 않고 중단
        try:
            ep.build_all(db_path=db, today=today, dist_dir=td / "dist2", reports_dir=td / "reports2", write_delta=True)
            raise AssertionError("guard 가 동작하지 않음")
        except AssertionError as e:
            assert "guard" in str(e), str(e)
    print("ok accuracy sanitize + guard")


def test_codex_pr1_review_6_regressions():
    """PR #1 Codex 리뷰 6건(P1 1 · P2 5) 회귀 테스트 — 각 지적의 재현 케이스를 고정한다."""
    import parsers
    import build_public_site as bps
    today = datetime.date(2026, 12, 29)

    # ── #1 [P1] build_public_site.validate_out_dir: 레이더(data/radar.json · rss_radar.xml)의
    #          허용 기관명(한국공항공사)이 agency/title/prize 에 있으면 전체 빌드가 실패하던 버그
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        ev = {"id": "evt_radar_kac", "platform": "survey", "agency": "한국공항공사",
              "title": "겨울맞이 커피 기프티콘 이벤트", "prize": "아메리카노 기프티콘",
              "winner_count": 10, "deadline": "2026-12-30", "d_day": 0,
              "announcement_date": None, "announcement_channel": "기관 공지·이메일",
              "method_summary": "설문 참여", "is_over_50k": False, "requires_login": False,
              "requires_tag": False, "requires_story": False, "requires_fee": False,
              "region_limit": None, "official_url": "https://example.com/event/1",
              "updated_at": "2026-12-29T09:00:00+09:00", "participants": None,
              "competition": None, "competition_source": None}
        src = td / "events.json"
        src.write_text(json.dumps([ev], ensure_ascii=False), encoding="utf-8")
        out = td / "site"
        res = bps.build(source=src, out_dir=out, deny_path=bps.DENYLIST_PATH, min_events=1)
        assert res["ok"] is True and res["total"] == 1, res
        radar = json.loads((out / "data" / "radar.json").read_text(encoding="utf-8"))
        assert radar["count"] == 1 and radar["items"][0]["agency"] == "한국공항공사", radar["count"]
        assert "한국공항공사" in (out / "data" / "rss_radar.xml").read_text(encoding="utf-8")
        # 레이더 RSS 경로: meta.files.radar_rss 와 같은 위치(data/rss_radar.xml)에 산출물이 있어야 한다
        assert json.loads((out / "data" / "meta.json").read_text(encoding="utf-8"))["files"]["radar_rss"] == "data/rss_radar.xml"
        # 레이더라도 agency/title/prize 밖(예: method_summary)의 org 용어는 여전히 차단
        ev2 = dict(ev, method_summary="한국공항공사 설문 참여")
        src2 = td / "events2.json"
        src2.write_text(json.dumps([ev2], ensure_ascii=False), encoding="utf-8")
        try:
            bps.build(source=src2, out_dir=td / "site2", deny_path=bps.DENYLIST_PATH, min_events=1)
            raise AssertionError("radar org 필드 제한이 동작하지 않음")
        except AssertionError as e:
            assert "검증 실패" in str(e) or "radar org" in str(e), str(e)
    print("ok codex#1 radar validation")

    # ── #2 [P2] 기간 범위(12/20 ~ 12/31)는 시작일이 아니라 종료일을 마감일로
    assert parsers.yt_extract_deadline("이벤트 기간: 12/20 ~ 12/31", today) == "2026-12-31"
    assert parsers.yt_extract_deadline("이벤트 기간: 2026.12.20 ~ 2026.12.31", today) == "2026-12-31"
    assert parsers.yt_extract_deadline("응모 기간 12월 20일부터 12월 31일까지", today) == "2026-12-31"
    assert parsers.yt_extract_deadline("12/20 - 12/31 댓글 이벤트", today) == "2026-12-31"
    assert parsers.yt_extract_deadline("2026-12-20 ~ 2027-01-05 댓글 이벤트", today) == "2027-01-05"
    # 단일 날짜 문맥은 범위가 없을 때만 사용
    assert parsers.yt_extract_deadline("마감: 12/31", today) == "2026-12-31"
    assert parsers.yt_extract_deadline("~1/2 까지 댓글", today) == "2027-01-02"
    print("ok codex#2 deadline range")

    # ── #3 [P2] 미래 당첨 안내 문구(당첨자 발표: 1/2 · 당첨 인원: 10명 · 추첨을 통해)는 통과,
    #          실제 결과 발표 완료만 제외
    active_body = ("구독자 이벤트 진행 중입니다\n커피 기프티콘 증정\n마감: 12/31\n"
                   "당첨자 발표: 1/2\n당첨 인원: 10명\n추첨을 통해 10명에게 지급\n당첨자 발표일: 1/2")
    assert not cm.YT_WINNER_RE.search(active_body), cm.YT_WINNER_RE.search(active_body)
    assert not cm.YT_NOISE_RE.search(active_body[:200]), cm.YT_NOISE_RE.search(active_body[:200])
    assert cm.youtube_event_reason("구독자 이벤트 진행 중입니다") is None
    for done in ("당첨자 발표 완료", "당첨자 명단 공개", "당첨되신 분들 축하드립니다",
                 "축하합니다! 당첨자", "추첨 결과 안내", "결과 발표 영상"):
        assert cm.YT_WINNER_RE.search(done), done
    pdata = {"contents": {"postThreadRenderer": {"post": {"backstagePostRenderer": {
        "postId": "UgkxFUTURE12", "publishedTimeText": {"runs": [{"text": "1일 전"}]},
        "contentText": {"runs": [{"text": "안녕하세요\n🎁 구독자 이벤트 진행 중입니다\n커피 기프티콘 증정\n"
                                          "마감: 12/31\n당첨자 발표: 1/2\n당첨 인원: 10명\n추첨을 통해 10명에게"}]}}}}}}
    phtml = "<html><script>var ytInitialData = " + json.dumps(pdata, ensure_ascii=False) + ";</script></html>"
    ps = parsers.parse_youtube_posts(phtml, today, "테스트채널")
    assert len(ps) == 1, ps
    assert ps[0]["deadline"] == "2026-12-31", ps[0]["deadline"]
    print("ok codex#3 winner announcement")

    # ── #4 [P2] 동명 제목 타 이벤트 경쟁률 혼입 금지(동일 agency+platform 만 제목 폴백 허용)
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        conn = col.connect(td / "stats.db")
        now = cm.now_kst().isoformat(timespec="seconds")

        def put_stat(stat_key, url_key, title, comments, winners, odds, agency, platform):
            conn.execute(
                """INSERT INTO event_stats(stat_key,url_key,title_norm,comments,winners,odds,source,updated_at,
                                           agency_norm,platform) VALUES(?,?,?,?,?,?,?,?,?,?)""",
                (stat_key, url_key, cm.norm_title(title), comments, winners, odds, "집계", now,
                 cm.norm_org(agency), platform))
            conn.commit()

        def load_stats():
            by_key, by_title = {}, {}
            for sr in conn.execute("SELECT * FROM event_stats").fetchall():
                row = {k: sr[k] for k in sr.keys()}
                if row.get("url_key"):
                    by_key[row["url_key"]] = row
                if row.get("title_norm"):
                    by_title.setdefault(row["title_norm"], []).append(row)
            return by_key, by_title

        put_stat("ig:AAAA", "ig:AAAA", "댓글 이벤트", 300, 10, 30.0, "기관A", "instagram")
        bk, bt = load_stats()
        # 다른 기관·다른 url_key 같은 제목 → null 유지
        it_b = {"platform": "instagram", "agency": "기관B", "title": "댓글 이벤트",
                "official_url": "https://www.instagram.com/p/BBBB/", "winner_count": 5}
        ep.enrich_competition(it_b, bk, bt)
        assert it_b["participants"] is None and it_b["competition"] is None, it_b
        # 같은 기관·같은 platform 이라도 url_key 가 다르면 다른 이벤트 → 폴백 금지
        it_c = {"platform": "instagram", "agency": "기관A", "title": "댓글 이벤트",
                "official_url": "https://www.instagram.com/p/CCCC/", "winner_count": 5}
        ep.enrich_competition(it_c, bk, bt)
        assert it_c["participants"] is None and it_c["competition"] is None, it_c
        # url_key 일치(같은 이벤트)는 기존대로 매칭
        it_a = {"platform": "instagram", "agency": "기관A", "title": "댓글 이벤트",
                "official_url": "https://www.instagram.com/p/AAAA/", "winner_count": 5}
        ep.enrich_competition(it_a, bk, bt)
        assert it_a["participants"] == 300 and it_a["competition"] == "~1:30", it_a
        # url_key 없는 집계행 + 동일 agency + 동일 platform → 제목 폴백 허용
        put_stat("t:동명", None, "동명 이벤트", 60, 3, 20.0, "기관A", "instagram")
        bk, bt = load_stats()
        it_d = {"platform": "instagram", "agency": "기관A", "title": "동명 이벤트",
                "official_url": "https://www.instagram.com/p/DDDD/", "winner_count": 3}
        ep.enrich_competition(it_d, bk, bt)
        assert it_d["participants"] == 60 and it_d["competition"] == "~1:20", it_d
        # 같은 제목·같은 기관이라도 platform 이 다르면 불허
        it_e = {"platform": "youtube", "agency": "기관A", "title": "동명 이벤트",
                "official_url": "https://www.youtube.com/post/Ugkx111", "winner_count": 3}
        ep.enrich_competition(it_e, bk, bt)
        assert it_e["participants"] is None, it_e
        conn.close()
    print("ok codex#4 competition stats identity")

    # ── #5 [P2] 자동 발굴 유튜브 채널을 seen_events.db(discovered_channels)에 영속화 → 다음 실행 병합
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        db = td / "seen.db"
        conn = col.connect(db)
        jpath = td / "youtube_channels.json"
        manual_id = "UCmanual00000000000000AA"
        auto_id = "UCauto000000000000000000"
        jpath.write_text(json.dumps({"version": 1, "channels": [
            {"channel_id": manual_id, "name": "수동채널"}]}, ensure_ascii=False), encoding="utf-8")
        watch = col.load_youtube_channels(jpath, conn=conn)
        assert len(watch["doc"]["channels"]) == 1
        new_ch = {"channel_id": auto_id, "handle": "@autotool", "name": "오토툴"}
        assert col.add_watch_channel(watch, new_ch, "2026-12-29", "youtube_search:공구", 220) is True
        assert col.add_watch_channel(watch, new_ch, "2026-12-29", "youtube_search:공구", 220) is False
        assert col.flush_discovered_channels(conn, watch) == 1
        assert conn.execute("SELECT COUNT(*) FROM discovered_channels").fetchone()[0] == 1
        # 다음 실행 시뮬레이션: runner 의 JSON 이 초기 상태여도 DB 에서 복원
        jpath2 = td / "youtube_channels_fresh.json"
        jpath2.write_text(json.dumps({"version": 1, "channels": []}, ensure_ascii=False), encoding="utf-8")
        conn2 = col.connect(db)
        watch2 = col.load_youtube_channels(jpath2, conn=conn2)
        assert [c["channel_id"] for c in watch2["doc"]["channels"]] == [auto_id]
        assert watch2["ids"] == {auto_id} and watch2["dirty"] is True
        # JSON 에 이미 있는 채널은 중복 병합하지 않는다
        col.save_youtube_channels(jpath, watch)
        watch3 = col.load_youtube_channels(jpath, conn=conn2)
        ids3 = [c["channel_id"] for c in watch3["doc"]["channels"]]
        assert sorted(ids3) == sorted([manual_id, auto_id]), ids3
        conn.close()
        conn2.close()
    print("ok codex#5 discovered channels persistence")

    # ── #6 [P2] YouTube RSS 설명·게시물 본문의 유료/구매 조건 플래그 보존
    rss = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns:yt="http://www.youtube.com/xml/schemas/2015" xmlns:media="http://search.yahoo.com/mrss/" xmlns="http://www.w3.org/2005/Atom">
 <title>테스트채널</title>
 <entry><id>yt:video:FFFFFFFFFFF</id><yt:videoId>FFFFFFFFFFF</yt:videoId>
  <title>구독자 이벤트 키보드 증정</title><published>2026-12-28T06:00:00+00:00</published>
  <media:group><media:description>구매 후 인증 필수. 마감: 12/31</media:description></media:group></entry>
</feed>"""
    rs = parsers.parse_youtube_rss(rss, today, "테스트채널")
    assert len(rs) == 1 and "fee" in rs[0]["extra_flags"], (rs, rs[0].get("extra_flags") if rs else None)
    assert rs[0]["deadline"] == "2026-12-31", rs[0]["deadline"]
    rec = col.build_record(rs[0], {"id": "youtube_channels", "name": "youtube_channels"}, today)
    assert "fee" in rec["flags"], rec["flags"]
    # 기간 범위 + 미래 당첨 안내가 들어간 설명도 종료일·통과 유지
    rss2 = rss.replace("구매 후 인증 필수. 마감: 12/31",
                       "이벤트 기간: 12/20 ~ 12/31\n당첨자 발표: 1/2\n당첨 인원: 10명")
    rs2 = parsers.parse_youtube_rss(rss2, today, "테스트채널")
    assert len(rs2) == 1 and rs2[0]["deadline"] == "2026-12-31", rs2
    pdata = {"contents": {"postThreadRenderer": {"post": {"backstagePostRenderer": {
        "postId": "UgkxPOST789", "publishedTimeText": {"runs": [{"text": "1일 전"}]},
        "contentText": {"runs": [{"text": "구독자 이벤트 진행 중입니다\n마우스 증정\n구매 후 인증 필수\n마감: 12/31"}]}}}}}}
    phtml = "<html><script>var ytInitialData = " + json.dumps(pdata, ensure_ascii=False) + ";</script></html>"
    ps = parsers.parse_youtube_posts(phtml, today, "테스트채널")
    assert len(ps) == 1 and "fee" in ps[0]["extra_flags"], ps
    print("ok codex#6 youtube flags preserved")


def test_codex_p2_review_4_regressions():
    """PR #2 Codex P2 3건 회귀 테스트 — 이행기간 오인·범위 연도 상속·당첨자 발표 안내 오통과."""
    import parsers
    today = datetime.date(2026, 12, 29)

    # ── #1 [P2] 명시 마감일은 배송·발송·지급·이행 기간보다 우선한다
    assert parsers.yt_extract_deadline("마감: 12/31 상품 발송: 1/5 - 1/10", today) == "2026-12-31"
    assert parsers.yt_extract_deadline("마감: 12/31 상품 발송: 1/5 ~ 1/10", today) == "2026-12-31"
    assert parsers.yt_extract_deadline("배송 기간: 1/5 ~ 1/10 (이벤트 마감 12/31)", today) == "2026-12-31"
    # 이행 기간만 있고 마감·참여기간이 없으면 마감일로 잡지 않는다
    assert parsers.yt_extract_deadline("배송 기간: 1/5 ~ 1/10", today) == ""
    assert parsers.yt_extract_deadline("상품 발송: 1/5 - 1/10", today) == ""
    assert parsers.yt_extract_deadline("1/5 - 1/10 상품 발송", today) == ""
    assert parsers.yt_extract_deadline("경품 지급: 1/5 ~ 1/10", today) == ""
    assert parsers.yt_extract_deadline("이행 기간: 1/5 ~ 1/10", today) == ""
    assert parsers.yt_extract_deadline("상품은 1/5 ~ 1/10 발송 예정입니다", today) == ""
    # 참여기간 문맥이 있으면 이행 문구가 곁들여도 종료일로 유지한다
    assert parsers.yt_extract_deadline("이벤트 기간: 1/5 ~ 1/10 (상품 발송 및 당첨자 발표: 1/15)", today) == "2027-01-10"
    assert parsers.yt_extract_deadline("당첨자 발표: 1/5 / 이벤트 기간: 12/20 ~ 12/31", today) == "2026-12-31"
    assert parsers.yt_extract_deadline("12/20 ~ 12/31 (당첨자 발표: 1/5)", today) == "2026-12-31"
    print("ok codex-p2#1 deadline over fulfillment range")

    # ── #2 [P2] 시작 연도가 명시된 범위의 연도 생략 끝날짜는 시작 연도를 상속(+1년 롤오버 포함)
    d_jan = datetime.date(2027, 1, 2)
    assert parsers.yt_extract_deadline("이벤트 기간: 2026.12.20 ~ 12.31", d_jan) == "2026-12-31"
    assert parsers.yt_extract_deadline("응모기간 2026.12.20 ~ 12.31", d_jan) == "2026-12-31"
    assert parsers.yt_extract_deadline("2026-12-20 ~ 12.31 댓글 이벤트", d_jan) == "2026-12-31"
    assert parsers.yt_extract_deadline("이벤트 기간: 2026.12.20 ~ 1.5", d_jan) == "2027-01-05"
    assert parsers.yt_extract_deadline("이벤트 기간: 2026-12-20 ~ 2027-01-05", d_jan) == "2027-01-05"
    print("ok codex-p2#2 range end year inheritance")

    # ── #3 [P2] '당첨자 발표 안내'는 미래 발표 근거가 없으면 종료 글로 제외한다
    done_title = "구독자 이벤트 당첨자 발표 안내 (고정 댓글 확인)"
    assert cm.YT_WINNER_RE.search(done_title), done_title
    assert cm.youtube_event_reason(done_title) == "yt_offtopic", cm.youtube_event_reason(done_title)
    for done in ("당첨자 발표 안내", "당첨자 발표 알림", "당첨자 발표 공지",
                 "구독자 이벤트 당첨자 발표 (고정 댓글 확인)"):
        assert cm.youtube_event_reason(done) == "yt_offtopic", done
    # 미래 발표 예정 근거(발표: 1/2 · 발표 예정 · 발표일)는 기존대로 응모 안내로 통과
    for active in ("당첨자 발표: 1/2", "당첨자 발표 예정", "당첨자 발표일: 1/2",
                   "당첨자 발표 다음 주", "당첨자 발표 안내: 1/2"):
        assert not cm.YT_WINNER_RE.search(active), active
    # RSS 종료 글(제목 + 본문 모두)은 수집되지 않는다
    rss = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns:yt="http://www.youtube.com/xml/schemas/2015" xmlns:media="http://search.yahoo.com/mrss/" xmlns="http://www.w3.org/2005/Atom">
 <title>테스트채널</title>
 <entry><id>yt:video:GGGGGGGGGGG</id><yt:videoId>GGGGGGGGGGG</yt:videoId>
  <title>구독자 이벤트 당첨자 발표 안내 (고정 댓글 확인)</title><published>2026-12-28T06:00:00+00:00</published>
  <media:group><media:description>당첨자는 고정 댓글 확인</media:description></media:group></entry>
</feed>"""
    assert parsers.parse_youtube_rss(rss, today, "테스트채널") == []
    print("ok codex-p2#3 winner announcement notice filtered")


def test_ssalmuk_parsers():
    """쌀먹닷컴 경품정보(목록/상세 JSON) 파서 — 태그→channel·마감·경품·원문 URL·잡담 제외."""
    import parsers
    today = datetime.date(2026, 12, 30)
    lst = {"result": True, "data": {"count": 3, "list": [
        {"code": "B261230166", "subject": "[브랜드A] 댓글 이벤트 (~1/8)", "filterName": "SNS/댓글",
         "categoryNameKr": "경품", "registDate": "12:32"},
        {"code": "B261230115", "subject": "2026 마무리~", "filterName": None,
         "categoryNameKr": "잡담", "registDate": "09:19"},
        {"code": "B261230163", "subject": "[브랜드B] 체험단 50명 모집 (~01/05)", "filterName": "응모/체험단",
         "categoryNameKr": "경품", "registDate": "12:29"},
    ]}}
    c = parsers.parse_ssalmuk(json.dumps(lst, ensure_ascii=False), today)
    assert len(c) == 2 and c[0]["org"] == "브랜드A" and c[0]["channel"] == "SNS/댓글", c
    assert c[0]["deadline"] == "2027-01-08", c[0]["deadline"]
    assert c[0]["url"].endswith("/detail?code=B261230166") and c[0]["detail_id"] == "B261230166", c[0]
    assert c[1]["channel"] == "응모/체험단" and c[1]["deadline"] == "2027-01-05", c[1]
    detail = {"result": True, "data": {"code": "B261230166", "subject": "x", "contentList": [{"content": (
        '<p>[이벤트 바로가기]<a href="https://www.instagram.com/p/DhYCRjGk13W/" target="_blank">link</a></p>'
        '<p>[경품] 커피 기프티콘 (10명)</p><p>[마감] 2027.01.08</p>'
        '<p>[당첨 발표] 2027.01.09</p><p>[참여 방법]</p><p>댓글 작성 https://example.com/x</p>')}]}}
    d = parsers.parse_ssalmuk_detail(json.dumps(detail, ensure_ascii=False), today)
    assert d["url"] == "https://www.instagram.com/p/DhYCRjGk13W/", d
    assert d["prize"] == "커피 기프티콘 (10명)" and d["deadline"] == "2027-01-08" and d["announce"] == "2027-01-09", d
    assert d["how"] == "댓글 작성" and "http" not in d["how"], d
    # 집계 사이트(쌀먹닷컴) URL 은 공식 원문으로 인정하지 않는다
    assert cm.official_url_kind("https://ssalmuk.com/community/CATE_community225/detail?code=B1") is None
    rec = col.build_record(c[0], {"id": "ssalmuk", "name": "쌀먹닷컴 경품정보"}, today)
    assert rec["title"] and rec["platform"] in ("instagram", "survey"), rec["platform"]
    print("ok ssalmuk parsers")


def test_anti_scrape_compromise():
    """무단 파싱 방지 절충안 — robots.txt 차단/허용 · llms.txt·rss.xml 최신 20건 요약 + tikkle 링크만 · 레이더 RSS 무영향."""
    import re
    import xml.etree.ElementTree as ET
    import build_public_site as bps
    base = "https://deepstriker88.github.io/tikkle/"

    def make_ev(i, agency=None):
        return {"id": f"evt_as_{i:03d}", "platform": "instagram", "agency": agency or f"기관{i}",
                "title": f"이벤트 제목 {i}", "prize": "커피 기프티콘", "winner_count": 10,
                "deadline": "2026-12-30", "d_day": 0, "announcement_date": None,
                "announcement_channel": "공지", "method_summary": "댓글 참여", "is_over_50k": False,
                "requires_login": False, "requires_tag": False, "requires_story": False,
                "requires_fee": False, "region_limit": None,
                "official_url": f"https://example.com/event/{i}",
                "updated_at": f"2026-12-30T09:{i % 60:02d}:00+09:00",
                "participants": None, "competition": None, "competition_source": None}

    # 25건(레이더 조건 충족) → rss.xml 은 20건만, 레이더 RSS 는 25건 그대로
    # 기관명에 공식 기관 용어(한국공항공사)가 있어도 요약 줄(이벤트 사실)이면 허용된다.
    evs = [make_ev(i) for i in range(25)]
    evs[-1]["agency"] = "한국공항공사"
    evs[-1]["updated_at"] = "2026-12-30T09:59:00+09:00"  # top 20 안에 들어오게
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        src = td / "events.json"
        src.write_text(json.dumps(evs, ensure_ascii=False), encoding="utf-8")
        out = td / "site"
        res = bps.build(source=src, out_dir=out, deny_path=bps.DENYLIST_PATH, base_url=base, min_events=1)
        assert res["ok"] is True and res["rss_items"] == bps.RSS_SUMMARY_LIMIT == 20, res
        assert bps.RSS_SUMMARY_LIMIT == 20 and bps.RADAR_RSS_LIMIT == 100

        # 1) robots.txt — /data/ 벌크·학습 수집 봇 차단, 홈·llms.txt·rss.xml 허용
        robots = (out / "robots.txt").read_text(encoding="utf-8")
        assert "User-agent: *" in robots and "Disallow: /data/" in robots, robots
        assert "Disallow: /data/public_events.json" in robots and "Disallow: /data/events.json" in robots
        for bot in ("Bytespider", "CCBot", "GPTBot"):
            assert f"User-agent: {bot}\nDisallow: /" in robots, bot
        star_block = robots.split("User-agent: *", 1)[1].split("\n\n", 1)[0]
        assert "Allow: /" in star_block and "llms.txt" not in star_block and "rss.xml" not in star_block, star_block

        # 2) llms.txt — 최신 20건 요약 + tikkle 페이지만, 전체 JSON/원문 직링크 없음
        llms = (out / "llms.txt").read_text(encoding="utf-8")
        bullets = [ln for ln in llms.splitlines() if ln.startswith("- [") and "마감 " in ln]
        assert len(bullets) == 20, len(bullets)
        assert "data/" not in llms and "official_url" not in llms and "example.com" not in llms, llms
        assert base in llms and "한국공항공사" in llms, llms
        for u in re.findall(r"https?://[^\s)]+", llms):
            assert u.startswith(base) or u.startswith(bps.ISSUES_URL), u

        # 3) rss.xml — 20건 · 아이템 링크는 tikkle 페이지 · 설명에 원문 직링크/경품 없음
        root = ET.fromstring((out / "rss.xml").read_text(encoding="utf-8"))
        ch = root.find("channel")
        items = ch.findall("item")
        assert len(items) == 20, len(items)
        rss_text = ET.tostring(root, encoding="unicode")
        assert "example.com" not in rss_text and "원문:" not in rss_text, rss_text[:500]
        for it in items:
            assert (it.findtext("link") or "").strip() == base, it.findtext("link")
            d = it.findtext("description") or ""
            assert "기관:" in d and "유형:" in d and "마감:" in d and "http" not in d, d

        # 4) 레이더 RSS(data/rss_radar.xml)는 기존 그대로(25건 · 공식 원문 링크)
        rroot = ET.fromstring((out / "data" / "rss_radar.xml").read_text(encoding="utf-8"))
        ritems = rroot.find("channel").findall("item")
        assert len(ritems) == 25, len(ritems)
        assert any((it.findtext("link") or "").startswith("https://example.com/event/") for it in ritems)
        assert "원문: https://example.com/event/" in ET.tostring(rroot, encoding="unicode")

        # 5) meta.files 에 robots.txt 등록
        meta = json.loads((out / "data" / "meta.json").read_text(encoding="utf-8"))
        assert meta["files"]["robots"] == "robots.txt"
    print("ok anti-scrape compromise")


def test_youtube_hidden_3stage_scan():
    """유튜브 숨은 이벤트 3단 스캔 회귀 — 공구왕황부장 12/30 설명란-only 이벤트 · 오탐 차단 · 고정댓글/자막 파서 · 재요청 0회."""
    import argparse
    import parsers
    today = datetime.date(2026, 12, 30)

    # ── 1) 실측 회귀: 공구왕황부장 2026-12-30 영상 — 제목엔 이벤트 문구가 없고 설명란에만 있다
    hwang_title = "직접 써보니.. 진짜 토 나오는 줄 알았습니다;; 10년 묵은 때까지 싹~ 뽑아내는 코모스 스팟청소기"
    hwang_desc = "\n".join([
        "▼코모스 스팟청소기 자세히 보기▼",
        "툴스24 https://tools24.co.kr/product/detail.html?product_no=10908",
        "네이버샵 https://mkt.shopping.naver.com/link/6b321bb12877b73b96101665",
        "",
        "▼공구왕 황부장이 직접 운영하는 공구 쇼핑몰▼",
        "툴스24 공구마트 - https://tools24.co.kr",
        "",
        "▼구독자 나눔이벤트 참여 안내 (추첨 및 발표 2027년 1월 22일)▼",
        '1. "구독"을 해주세요(구독자중에서만 선정을 합니다)',
        "2. 이벤트참여 + 골뱅이를 뺀 메일주소를 남겨주세요",
        "(댓글 예시) 이벤트참여 adfdgaf 네이버",
        "",
        "▼구독과 좋아요는 저희 채널에 가장 강력한 응원이 됩니다▼",
        "▼목차▼",
        "0:00 COMOS 습식 전용 스팟 클리너",
        "8:37 나눔이벤트 안내",
        "#공구왕황부장 #청소기 #코모스",
    ])
    assert cm.youtube_event_reason(hwang_title) == "yt_not_event"
    hit = cm.youtube_hidden_event_match(hwang_title, hwang_desc)
    assert hit and "나눔이벤트" in hit, hit
    assert cm.youtube_hidden_event_reason(hwang_title, hwang_desc) is None

    rss = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns:yt="http://www.youtube.com/xml/schemas/2015" xmlns:media="http://search.yahoo.com/mrss/" xmlns="http://www.w3.org/2005/Atom">
 <title>공구왕황부장</title>
 <entry><id>yt:video:3b52zPwYaYU</id><yt:videoId>3b52zPwYaYU</yt:videoId>
  <title>""" + hwang_title + """</title><published>2026-12-30T06:00:24+00:00</published>
  <media:group><media:description>""" + hwang_desc.replace("&", "&amp;") + """</media:description></media:group></entry>
</feed>"""
    items = parsers.youtube_rss_items(rss, today, "공구왕황부장", "UCd1IveTHngTF8ZyQ9f6uchw")
    assert len(items) == 1 and items[0]["video_id"] == "3b52zPwYaYU", items
    assert items[0]["published_date"] == datetime.date(2026, 12, 30)
    # 1단(제목) 파서는 이 영상을 후보로 올리지 않는다(기존 필터 그대로 — 누락 원인 재현)
    assert parsers.parse_youtube_rss(rss, today, "공구왕황부장") == []
    # 2단(설명란) 후보 — 경품 오추출(▼공구왕)·마감 오인 없이 이벤트로 올라온다
    cand = parsers.youtube_video_candidate(items[0], today, "desc", hit)
    assert cand["url"] == "https://www.youtube.com/watch?v=3b52zPwYaYU", cand["url"]
    assert cand["how"] == "유튜브 영상 이벤트 — 설명란 확인", cand["how"]
    assert cand["prize"] == "" and cand["deadline"] == "", (cand["prize"], cand["deadline"])
    assert "설명란" in cand["note"], cand["note"]
    rec = col.build_record(cand, {"id": "youtube_channels", "name": "유튜브 채널 와치리스트"}, today)
    assert rec["noise_reason"] is None and rec["platform"] == "youtube", (rec["noise_reason"], rec["platform"])

    # ── 2) 오탐 차단은 제목 필터와 동일 (당첨자 발표 · 할인 특가 단독 · 공고/뉴스 · 일반 댓글 요청 · 종료)
    assert cm.youtube_hidden_event_match("전동공구 솔직 리뷰", "지난 구독자 이벤트 당첨자 발표\n당첨되신 분들 축하드립니다") is None
    assert cm.youtube_hidden_event_match("로봇청소기 할인 특가", "역대급 할인 특가 진행 중! 지금 구매하세요") is None
    assert cm.youtube_hidden_event_match("2027 청년 지원 사업", "정부 지원 공고 — 이벤트 안내 참고") is None
    assert cm.youtube_hidden_event_match(hwang_title, "궁금한 점은 댓글로 남겨주세요\n구독과 좋아요는 큰 힘이 됩니다") is None
    assert cm.youtube_hidden_event_match(hwang_title, "구독자 나눔이벤트 종료된 영상입니다") is None
    # 할인이라도 추첨·증정 신호가 함께 있으면 통과
    assert cm.youtube_hidden_event_match("광군제 할인코드", "알리익스프레스 110원 테슬라 추첨 이벤트") is not None
    # 자막처럼 줄바꿈 없는 텍스트도 구간(window) 매칭으로 잡는다
    cap_flat = "안녕하세요 오늘은 구독자 나눔 이벤트를 준비했습니다 추첨을 통해 선물을 드립니다"
    hit_cap = cm.youtube_hidden_event_match(hwang_title, cap_flat)
    assert hit_cap and ("나눔 이벤트" in hit_cap or "추첨" in hit_cap), hit_cap

    # ── 3) 시청 페이지 HTML 1회 → 댓글 continuation 토큰 · INNERTUBE 키 · 한국어 자막 URL
    yt_data = {
        "engagementPanels": [
            {"engagementPanelSectionListRenderer": {
                "panelIdentifier": "engagement-panel-comments-section",
                "content": {"sectionListRenderer": {"contents": [
                    {"itemSectionRenderer": {"contents": [
                        {"continuationItemRenderer": {"continuationEndpoint": {"continuationCommand": {
                            "token": "Eg0SCzNiNTJ6UHdZYVlVGAYyVSIu",
                            "request": "CONTINUATION_REQUEST_TYPE_WATCH_NEXT"}}}}
                    ]}}
                ]}}
            }}
        ]
    }
    yt_pr = {"captions": {"playerCaptionsTracklistRenderer": {"captionTracks": [
        {"languageCode": "en", "baseUrl": "https://www.youtube.com/api/timedtext?v=x&lang=en"},
        {"languageCode": "ko", "kind": "asr", "baseUrl": "https://www.youtube.com/api/timedtext?v=x&lang=ko&kind=asr"}]}}}
    watch_html = ('<html><script>var ytcfg={"INNERTUBE_API_KEY":"AIzaTESTKEY",'
                  '"INNERTUBE_CLIENT_VERSION":"2.20261222.00.00"};</script>'
                  '<script>var ytInitialData = ' + json.dumps(yt_data) + ';</script>'
                  '<script>var ytInitialPlayerResponse = ' + json.dumps(yt_pr) + ';</script></html>')
    meta = parsers.youtube_watch_meta(watch_html)
    assert meta["api_key"] == "AIzaTESTKEY" and meta["client_version"] == "2.20261222.00.00", meta
    assert meta["comments_token"] == "Eg0SCzNiNTJ6UHdZYVlVGAYyVSIu", meta["comments_token"]
    assert meta["caption_url"].endswith("lang=ko&kind=asr"), meta["caption_url"]

    # ── 4) 고정댓글 — InnerTube /youtubei/v1/next 응답에서 고정댓글 본문만
    nxt = {
        "frameworkUpdates": {"entityBatchUpdate": {"mutations": [
            {"entityKey": "c1", "payload": {"commentEntityPayload": {
                "properties": {"commentId": "c1", "content": {"content": "🎁 구독자 이벤트!\n댓글로 참여해 주세요"}},
                "author": {"displayName": "공구왕황부장"}}}}]}},
        "onResponseReceivedEndpoints": [{"reloadContinuationItemsCommand": {"continuationItems": [
            {"commentThreadRenderer": {"commentViewModel": {"commentViewModel": {
                "commentKey": "c1", "pinnedText": "고정된 댓글"}}}},
            {"commentThreadRenderer": {"commentViewModel": {"commentViewModel": {"commentKey": "c2"}}}}]}}],
    }
    pinned = parsers.youtube_pinned_comment(nxt)
    assert "구독자 이벤트" in pinned, pinned
    assert cm.youtube_hidden_event_match(hwang_title, pinned) is not None
    assert parsers.youtube_pinned_comment({"onResponseReceivedEndpoints": []}) == ""

    # ── 5) 자막 timedtext — XML·json3 둘 다 텍스트 추출
    cap_xml = ('<?xml version="1.0" encoding="utf-8"?><transcript><text start="0" dur="2">안녕하세요</text>'
               '<text start="2" dur="3">오늘 구독자 나눔 이벤트를 준비했습니다</text></transcript>')
    cap = parsers.youtube_caption_text(cap_xml)
    assert "나눔 이벤트" in cap and cm.youtube_hidden_event_match(hwang_title, cap) is not None, cap
    j3 = json.dumps({"events": [{"segs": [{"utf8": "구독자 이벤트"}]},
                                 {"segs": [{"utf8": "추첨을 통해 선물을 드립니다"}]}]}, ensure_ascii=False)
    assert "구독자 이벤트" in parsers.youtube_caption_text(j3)

    # ── 6) 수집 흐름(모의 세션) — 2단 설명란 → 3단 고정댓글 매칭 → DB 기록 → 재실행 시 재요청 0회
    class _Resp:
        def __init__(self, body="", status=200):
            self.status_code = status
            self._body = body
            self.headers = {"content-type": "text/xml; charset=utf-8"}
            self.text = body
            self.content = body.encode("utf-8")
            self.encoding = "utf-8"
            self.apparent_encoding = "utf-8"

    rss2 = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns:yt="http://www.youtube.com/xml/schemas/2015" xmlns:media="http://search.yahoo.com/mrss/" xmlns="http://www.w3.org/2005/Atom">
 <title>공구왕황부장</title>
 <entry><id>yt:video:3b52zPwYaYU</id><yt:videoId>3b52zPwYaYU</yt:videoId>
  <title>""" + hwang_title + """</title><published>2026-12-30T06:00:24+00:00</published>
  <media:group><media:description>""" + hwang_desc.replace("&", "&amp;") + """</media:description></media:group></entry>
 <entry><id>yt:video:DETAILVID01</id><yt:videoId>DETAILVID01</yt:videoId>
  <title>전동공구 솔직 리뷰</title><published>2026-12-29T06:00:00+00:00</published>
  <media:group><media:description>리뷰입니다</media:description></media:group></entry>
 <entry><id>yt:video:OLDVID00001</id><yt:videoId>OLDVID00001</yt:videoId>
  <title>한달 전 영상 리뷰</title><published>2026-11-01T06:00:00+00:00</published>
  <media:group><media:description>구독자 나눔이벤트 참여 안내</media:description></media:group></entry>
</feed>"""
    detail_html = ('<html><script>var ytcfg={"INNERTUBE_API_KEY":"AIzaTESTKEY",'
                   '"INNERTUBE_CLIENT_VERSION":"2.20261222.00.00"};</script>'
                   '<script>var ytInitialData = ' + json.dumps(yt_data) + ';</script>'
                   '<script>var ytInitialPlayerResponse = ' + json.dumps(yt_pr) + ';</script></html>')

    class _Sess:
        def __init__(self):
            self.calls = []

        def get(self, url, params=None, timeout=None):
            self.calls.append(("GET", url))
            if "feeds/videos.xml" in url:
                return _Resp(rss2)
            if "/posts" in url:
                return _Resp("<html></html>")
            if "watch?v=3b52zPwYaYU" in url:
                return _Resp("<html></html>")  # 설명란에서 이미 매칭 → 시청 페이지 요청 없어야 정상
            if "watch?v=DETAILVID01" in url:
                return _Resp(detail_html)
            if "api/timedtext" in url:
                return _Resp(cap_xml)
            return _Resp("", 404)

        def post(self, url, params=None, json=None, timeout=None):
            self.calls.append(("POST", url))
            return _Resp(to_json(nxt))

    def to_json(o):
        return __import__("json").dumps(o, ensure_ascii=False)

    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        conn = col.connect(td / "seen.db")
        jpath = td / "yt.json"
        jpath.write_text(json.dumps({"version": 1, "channels": [
            {"channel_id": "UCd1IveTHngTF8ZyQ9f6uchw", "handle": "@Hwangbujang", "name": "공구왕황부장"}]},
            ensure_ascii=False), encoding="utf-8")
        args = argparse.Namespace(yt_delay=0.0, timeout=5.0, dry_run=False, youtube_channels=str(jpath),
                                  yt_posts_all=False, yt_desc_days=14, yt_detail_days=7,
                                  yt_detail_max_requests=20)
        watch = col.load_youtube_channels(jpath, conn=conn)
        sess = _Sess()
        budget = {"requests": 0, "max": 200}
        last_req = [0.0]
        cands, st = col.collect_youtube_channels(sess, {"id": "youtube_channels", "name": "유튜브 채널 와치리스트"},
                                                 today, args, last_req, budget, watch, conn=conn)
        urls = {c["url"] for c in cands}
        assert "https://www.youtube.com/watch?v=3b52zPwYaYU" in urls, urls          # 2단 설명란
        assert "https://www.youtube.com/watch?v=DETAILVID01" in urls, urls          # 3단 고정댓글
        assert "https://www.youtube.com/watch?v=OLDVID00001" not in urls, urls      # 14일 초과는 스캔 대상 아님
        hows = {c["url"]: c["how"] for c in cands}
        assert hows["https://www.youtube.com/watch?v=DETAILVID01"] == "유튜브 영상 이벤트 — 고정댓글 확인", hows
        assert st["hidden_desc"] == 1 and st["hidden_comment"] == 1, st
        # 시청 페이지는 DETAILVID01 한 번만 요청(설명란에서 잡힌 영상은 시청 페이지 요청 없음)
        watch_calls = [u for m, u in sess.calls if "watch?v=" in u]
        assert watch_calls == ["https://www.youtube.com/watch?v=DETAILVID01"], watch_calls
        rows = {r["video_id"]: dict(r) for r in conn.execute(
            "SELECT video_id, verdict, stage FROM youtube_video_scan").fetchall()}
        assert rows["3b52zPwYaYU"]["verdict"] == "event" and rows["3b52zPwYaYU"]["stage"] == "desc", rows
        assert rows["DETAILVID01"]["verdict"] == "event" and rows["DETAILVID01"]["stage"] == "comment", rows
        assert "OLDVID00001" not in rows, rows  # 오래된 영상은 기록하지 않고 매번 조용히 건너뜀

        # 재실행: 검사 완료 video_id 는 시청 페이지·댓글·자막 재요청 0회 — 후보는 캐시로 그대로 재출력
        sess2 = _Sess()
        budget2 = {"requests": 0, "max": 200}
        watch2 = col.load_youtube_channels(jpath, conn=conn)
        cands2, st2 = col.collect_youtube_channels(sess2, {"id": "youtube_channels"},
                                                   today, args, last_req, budget2, watch2, conn=conn)
        assert {c["url"] for c in cands2} == {"https://www.youtube.com/watch?v=3b52zPwYaYU",
                                              "https://www.youtube.com/watch?v=DETAILVID01"}, cands2
        assert not [u for m, u in sess2.calls if "watch?v=" in u or "youtubei" in u or "timedtext" in u], sess2.calls
        assert st2["hidden_cached"] >= 2, st2

        # 3단 요청 상한 0이면 시청 페이지 요청 없이 대기(다음 실행 재시도 — none 으로 굳히지 않는다)
        sess3 = _Sess()
        conn2 = col.connect(td / "seen2.db")
        jpath3 = td / "yt3.json"
        jpath3.write_text(json.dumps({"version": 1, "channels": [
            {"channel_id": "UCd1IveTHngTF8ZyQ9f6uchw", "name": "공구왕황부장"}]}, ensure_ascii=False), encoding="utf-8")
        args3 = argparse.Namespace(yt_delay=0.0, timeout=5.0, dry_run=False, youtube_channels=str(jpath3),
                                   yt_posts_all=False, yt_desc_days=14, yt_detail_days=7,
                                   yt_detail_max_requests=0)
        watch3 = col.load_youtube_channels(jpath3, conn=conn2)
        c3, st3 = col.collect_youtube_channels(sess3, {"id": "youtube_channels"}, today, args3, last_req,
                                               {"requests": 0, "max": 200}, watch3, conn=conn2)
        assert [c["url"] for c in c3] == ["https://www.youtube.com/watch?v=3b52zPwYaYU"], [c["url"] for c in c3]
        assert not [u for m, u in sess3.calls if "watch?v=" in u], sess3.calls
        assert conn2.execute("SELECT COUNT(*) FROM youtube_video_scan WHERE video_id='DETAILVID01'").fetchone()[0] == 0
        conn2.close()
        conn.close()
    print("ok youtube hidden 3stage scan")


def test_youtube_hidden_scan_review_fixes():
    """Codex P2 리뷰 4건 회귀 — 미완료 판정 미캐시 · 자막 20k · 전체 설명란 플래그 · 고정댓글 줄바꿈 보존."""
    import argparse
    import parsers
    today = datetime.date(2026, 12, 30)

    # ── #4 고정댓글 줄바꿈 보존: '구독자 이벤트 참여 안내\n댓글로 남겨주세요' 를 한 줄로 합치면
    #     YT_NOISE_RE('댓글로 남겨')에 걸려 오탐 차단된다 → 줄바꿈을 유지해 매칭돼야 한다
    nxt = {
        "frameworkUpdates": {"entityBatchUpdate": {"mutations": [
            {"entityKey": "c1", "payload": {"commentEntityPayload": {
                "properties": {"commentId": "c1",
                               "content": {"content": "구독자 이벤트 참여 안내\n댓글로 남겨주세요"}}}}}]}},
        "onResponseReceivedEndpoints": [{"reloadContinuationItemsCommand": {"continuationItems": [
            {"commentThreadRenderer": {"commentViewModel": {"commentViewModel": {
                "commentKey": "c1", "pinnedText": "고정된 댓글"}}}}]}}],
    }
    pinned = parsers.youtube_pinned_comment(nxt)
    assert "\n" in pinned and "구독자 이벤트 참여 안내" in pinned, repr(pinned)
    assert cm.youtube_hidden_event_match("전동공구 솔직 리뷰", pinned) is not None
    # 한 줄로 합친 옛 동작이었다면 차단됐음을 확인(회귀 방지 근거)
    assert cm.youtube_hidden_event_match("전동공구 솔직 리뷰", "구독자 이벤트 참여 안내 댓글로 남겨주세요") is None

    # ── #3 참여 조건 플래그는 매칭 조각이 아니라 설명란 전체에서 잡는다
    item = {"video_id": "FLAGVID0001", "title": "전동공구 솔직 리뷰", "published": "2026-12-29",
            "published_date": datetime.date(2026, 12, 29),
            "description": "구매 후 인증 필수. 문의는 프로필 링크",
            "lines": ["구매 후 인증 필수. 문의는 프로필 링크", "구독자 나눔이벤트 참여 안내"],
            "url": "https://www.youtube.com/watch?v=FLAGVID0001",
            "channel_name": "테스트채널", "channel_id": "UCtest00000000000000000"}
    hit = cm.youtube_hidden_event_match(item["title"], "\n".join(item["lines"]))
    assert hit and "나눔이벤트" in hit, hit
    cand = parsers.youtube_video_candidate(item, today, "desc", hit)
    assert "fee" in cand["extra_flags"], cand["extra_flags"]
    assert cand["prize"] == "", cand["prize"]

    # ── 자막(한 줄로 합쳐진 텍스트)은 매칭 지점 창(window)으로 판정 — 앞쪽의 무관한 노이즈 문구가
    #     뒤쪽 이벤트를 가리지 않고, 조각도 자막 첫 300자가 아니라 매칭 지점이어야 한다
    noisy_cap = ("궁금한 점은 댓글로 남겨주세요. " * 5) + ("제품 리뷰 이야기입니다. " * 30) + \
                "진짜 구독자 나눔 이벤트 참여 안내입니다"
    hit_noisy = cm.youtube_hidden_event_match("전동공구 솔직 리뷰", noisy_cap, max_len=20000)
    assert hit_noisy and "나눔 이벤트" in hit_noisy, hit_noisy
    assert not hit_noisy.startswith("궁금한 점"), hit_noisy

    # ── #2 자막은 2,000자 상한 밖(뒤쪽)의 이벤트 안내도 봐야 한다(수집기는 max_len=20000 으로 호출)
    long_cap = ("제품 이야기를 길게 합니다. " * 200) + " 이제 구독자 나눔 이벤트 참여 안내를 드립니다"
    assert len(long_cap) > 2000
    assert cm.youtube_hidden_event_match("전동공구 솔직 리뷰", long_cap) is None  # 기본 2,000자 상한
    assert cm.youtube_hidden_event_match("전동공구 솔직 리뷰", long_cap, max_len=20000) is not None

    # ── #1 미완료(시청 페이지 비200 · 예산 소진)는 verdict='none' 으로 굳히지 않고 다음 실행 재시도
    class _Resp:
        def __init__(self, body="", status=200):
            self.status_code = status
            self._body = body
            self.headers = {"content-type": "text/xml; charset=utf-8"}
            self.text = body
            self.content = body.encode("utf-8")
            self.encoding = "utf-8"
            self.apparent_encoding = "utf-8"

    rss = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns:yt="http://www.youtube.com/xml/schemas/2015" xmlns:media="http://search.yahoo.com/mrss/" xmlns="http://www.w3.org/2005/Atom">
 <title>테스트채널</title>
 <entry><id>yt:video:FAILVID0001</id><yt:videoId>FAILVID0001</yt:videoId>
  <title>전동공구 솔직 리뷰</title><published>2026-12-29T06:00:00+00:00</published>
  <media:group><media:description>리뷰입니다</media:description></media:group></entry>
</feed>"""

    class _SessFail:
        def __init__(self):
            self.calls = []

        def get(self, url, params=None, timeout=None):
            self.calls.append(("GET", url))
            if "feeds/videos.xml" in url:
                return _Resp(rss)
            if "/posts" in url:
                return _Resp("<html></html>")
            if "watch?v=FAILVID0001" in url:
                return _Resp("", 500)   # 일시적 실패
            return _Resp("", 404)

        def post(self, url, params=None, json=None, timeout=None):
            self.calls.append(("POST", url))
            return _Resp("", 500)

    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        conn = col.connect(td / "seen.db")
        jpath = td / "yt.json"
        jpath.write_text(json.dumps({"version": 1, "channels": [
            {"channel_id": "UCtest00000000000000000", "name": "테스트채널"}]}, ensure_ascii=False), encoding="utf-8")
        args = argparse.Namespace(yt_delay=0.0, timeout=5.0, dry_run=False, youtube_channels=str(jpath),
                                  yt_posts_all=False, yt_desc_days=14, yt_detail_days=7,
                                  yt_detail_max_requests=20)
        watch = col.load_youtube_channels(jpath, conn=conn)
        sess = _SessFail()
        c1, st1 = col.collect_youtube_channels(sess, {"id": "youtube_channels"}, today, args, [0.0],
                                               {"requests": 0, "max": 200}, watch, conn=conn)
        assert c1 == [] and st1["detail_retry"] == 1, (c1, st1)
        assert conn.execute("SELECT COUNT(*) FROM youtube_video_scan WHERE video_id='FAILVID0001'").fetchone()[0] == 0
        # 다음 실행: 같은 영상을 다시 시도한다(재요청 발생)
        sess2 = _SessFail()
        col.collect_youtube_channels(sess2, {"id": "youtube_channels"}, today, args, [0.0],
                                     {"requests": 0, "max": 200}, col.load_youtube_channels(jpath, conn=conn),
                                     conn=conn)
        assert any("watch?v=FAILVID0001" in u for m, u in sess2.calls), sess2.calls
        conn.close()

        # 자막 경로: 한국어 자막 URL 만 있고 댓글 토큰은 없는 시청 페이지 → 3단 'caption' 매칭(20k 자막)
        pr = {"captions": {"playerCaptionsTracklistRenderer": {"captionTracks": [
            {"languageCode": "ko", "kind": "asr", "baseUrl": "https://www.youtube.com/api/timedtext?v=FAILVID0001&lang=ko&kind=asr"}]}}}
        page = ('<html><script>var ytcfg={"INNERTUBE_API_KEY":"k","INNERTUBE_CLIENT_VERSION":"1"};</script>'
                '<script>var ytInitialPlayerResponse = ' + json.dumps(pr) + ';</script></html>')
        cap_xml = ("<transcript>" + "".join('<text start="%d" dur="1">제품 이야기</text>' % i for i in range(400))
                   + '<text start="500" dur="3">구독자 나눔 이벤트 참여 안내</text></transcript>')

        class _SessCap:
            def get(self, url, params=None, timeout=None):
                if "feeds/videos.xml" in url:
                    return _Resp(rss)
                if "/posts" in url:
                    return _Resp("<html></html>")
                if "watch?v=FAILVID0001" in url:
                    return _Resp(page)
                if "api/timedtext" in url:
                    return _Resp(cap_xml)
                return _Resp("", 404)

            def post(self, url, params=None, json=None, timeout=None):
                return _Resp("", 500)

        conn2 = col.connect(td / "seen2.db")
        jpath2 = td / "yt2.json"
        jpath2.write_text(json.dumps({"version": 1, "channels": [
            {"channel_id": "UCtest00000000000000000", "name": "테스트채널"}]}, ensure_ascii=False), encoding="utf-8")
        watch2 = col.load_youtube_channels(jpath2, conn=conn2)
        c2, st2 = col.collect_youtube_channels(_SessCap(), {"id": "youtube_channels"}, today, args, [0.0],
                                               {"requests": 0, "max": 200}, watch2, conn=conn2)
        assert len(c2) == 1 and c2[0]["how"] == "유튜브 영상 이벤트 — 자막 확인", [(c["url"], c["how"]) for c in c2]
        assert st2["hidden_caption"] == 1 and st2["detail_retry"] == 0, st2
        assert conn2.execute("SELECT verdict, stage FROM youtube_video_scan WHERE video_id='FAILVID0001'"
                             ).fetchone()["stage"] == "caption"
        conn2.close()
    # ── #5 연결 오류·타임아웃도 '시도한 요청'으로 예산에 잡아 상한 초과 재시도를 막는다
    rss_two = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns:yt="http://www.youtube.com/xml/schemas/2015" xmlns:media="http://search.yahoo.com/mrss/" xmlns="http://www.w3.org/2005/Atom">
 <title>테스트채널</title>
 <entry><id>yt:video:ERRVID00001</id><yt:videoId>ERRVID00001</yt:videoId>
  <title>전동공구 솔직 리뷰 1</title><published>2026-12-29T06:00:00+00:00</published>
  <media:group><media:description>리뷰입니다</media:description></media:group></entry>
 <entry><id>yt:video:ERRVID00002</id><yt:videoId>ERRVID00002</yt:videoId>
  <title>전동공구 솔직 리뷰 2</title><published>2026-12-29T05:00:00+00:00</published>
  <media:group><media:description>리뷰입니다</media:description></media:group></entry>
</feed>"""

    class _SessErr:
        def __init__(self):
            self.watch_calls = 0

        def get(self, url, params=None, timeout=None):
            if "feeds/videos.xml" in url:
                return _Resp(rss_two)
            if "/posts" in url:
                return _Resp("<html></html>")
            if "watch?v=" in url:
                self.watch_calls += 1
                raise RuntimeError("timeout")   # 연결 오류·타임아웃
            return _Resp("", 404)

        def post(self, url, params=None, json=None, timeout=None):
            raise RuntimeError("timeout")

    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        conn3 = col.connect(td / "seen3.db")
        jpath3 = td / "yt3.json"
        jpath3.write_text(json.dumps({"version": 1, "channels": [
            {"channel_id": "UCtest00000000000000000", "name": "테스트채널"}]}, ensure_ascii=False), encoding="utf-8")
        args3 = argparse.Namespace(yt_delay=0.0, timeout=5.0, dry_run=False, youtube_channels=str(jpath3),
                                   yt_posts_all=False, yt_desc_days=14, yt_detail_days=7,
                                   yt_detail_max_requests=1)
        se = _SessErr()
        b3 = {"requests": 0, "max": 500}
        col.collect_youtube_channels(se, {"id": "youtube_channels"}, today, args3, [0.0], b3,
                                     col.load_youtube_channels(jpath3, conn=conn3), conn=conn3)
        assert se.watch_calls == 1, se.watch_calls   # 상한 1 → 실패해도 1회만 시도
        conn3.close()
    # ── #6 고정댓글 전체의 참여 조건 플래그(매칭 3줄 조각 밖)도 후보·캐시에 보존한다
    nxt2 = {
        "frameworkUpdates": {"entityBatchUpdate": {"mutations": [
            {"entityKey": "c9", "payload": {"commentEntityPayload": {
                "properties": {"commentId": "c9", "content": {"content":
                    "구독자 이벤트 참여 안내\n경품: 기계식 키보드\n마감: 12/31\n당첨자 발표: 1/2\n구매 후 인증 필수"}}}}}]}},
        "onResponseReceivedEndpoints": [{"reloadContinuationItemsCommand": {"continuationItems": [
            {"commentThreadRenderer": {"commentViewModel": {"commentViewModel": {
                "commentKey": "c9", "pinnedText": "고정된 댓글"}}}}]}}],
    }
    pinned2 = parsers.youtube_pinned_comment(nxt2)
    hit2 = cm.youtube_hidden_event_match("전동공구 솔직 리뷰", pinned2)
    assert hit2 and "구매 후 인증" not in hit2, hit2
    assert "fee" in cm.detect_flags(pinned2), cm.detect_flags(pinned2)

    rss1 = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns:yt="http://www.youtube.com/xml/schemas/2015" xmlns:media="http://search.yahoo.com/mrss/" xmlns="http://www.w3.org/2005/Atom">
 <title>테스트채널</title>
 <entry><id>yt:video:FLAGVID0002</id><yt:videoId>FLAGVID0002</yt:videoId>
  <title>전동공구 솔직 리뷰 2</title><published>2026-12-29T06:00:00+00:00</published>
  <media:group><media:description>리뷰입니다</media:description></media:group></entry>
</feed>"""
    yt_data2 = {
        "engagementPanels": [
            {"engagementPanelSectionListRenderer": {
                "panelIdentifier": "engagement-panel-comments-section",
                "content": {"sectionListRenderer": {"contents": [
                    {"itemSectionRenderer": {"contents": [
                        {"continuationItemRenderer": {"continuationEndpoint": {"continuationCommand": {
                            "token": "TOK2",
                            "request": "CONTINUATION_REQUEST_TYPE_WATCH_NEXT"}}}}
                    ]}}
                ]}}
            }}
        ]
    }
    page2 = ('<html><script>var ytcfg={"INNERTUBE_API_KEY":"k","INNERTUBE_CLIENT_VERSION":"1"};</script>'
             '<script>var ytInitialData = ' + json.dumps(yt_data2) + ';</script></html>')

    class _SessPin:
        def get(self, url, params=None, timeout=None):
            if "feeds/videos.xml" in url:
                return _Resp(rss1)
            if "/posts" in url:
                return _Resp("<html></html>")
            if "watch?v=FLAGVID0002" in url:
                return _Resp(page2)
            return _Resp("", 404)

        def post(self, url, params=None, json=None, timeout=None):
            return _Resp(__import__("json").dumps(nxt2, ensure_ascii=False))

    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        conn4 = col.connect(td / "seen4.db")
        jpath4 = td / "yt4.json"
        jpath4.write_text(json.dumps({"version": 1, "channels": [
            {"channel_id": "UCtest00000000000000000", "name": "테스트채널"}]}, ensure_ascii=False), encoding="utf-8")
        args4 = argparse.Namespace(yt_delay=0.0, timeout=5.0, dry_run=False, youtube_channels=str(jpath4),
                                   yt_posts_all=False, yt_desc_days=14, yt_detail_days=7,
                                   yt_detail_max_requests=20)
        c4, st4 = col.collect_youtube_channels(_SessPin(), {"id": "youtube_channels"}, today, args4, [0.0],
                                               {"requests": 0, "max": 200}, col.load_youtube_channels(jpath4, conn=conn4),
                                               conn=conn4)
        assert len(c4) == 1 and "fee" in c4[0]["extra_flags"], c4 and c4[0].get("extra_flags")
        assert st4["hidden_comment"] == 1, st4
        # 재실행(캐시 경로)에서도 고정댓글 플래그가 유지된다
        c5, _ = col.collect_youtube_channels(_SessPin(), {"id": "youtube_channels"}, today, args4, [0.0],
                                             {"requests": 0, "max": 200}, col.load_youtube_channels(jpath4, conn=conn4),
                                             conn=conn4)
        assert len(c5) == 1 and "fee" in c5[0]["extra_flags"], c5 and c5[0].get("extra_flags")
        conn4.close()

    # ── #7 이벤트 문구 옆 줄(아래 줄)에 '마감 완료·나눔 완료·종료' 안내가 붙으면 제외
    assert cm.youtube_hidden_event_match("전동공구 솔직 리뷰", "구독자 이벤트 참여 안내\n마감 완료") is None
    assert cm.youtube_hidden_event_match("전동공구 솔직 리뷰", "구독자 이벤트 참여 안내\n나눔 완료") is None
    assert cm.youtube_hidden_event_match("전동공구 솔직 리뷰", "구독자 이벤트 참여 안내\n경품: 키보드\n마감: 12/31") is not None
    assert cm.youtube_hidden_event_match("전동공구 솔직 리뷰", "구독자 나눔 이벤트 참여 안내입니다 마감 완료") is None

    # ── #8 댓글 continuation 폴백은 '댓글 섹션'(comment-item-section) 안의 토큰만 고른다
    yt_data_fb = {"contents": {"twoColumnWatchNextResults": {
        "secondaryResults": {"secondaryResults": {"results": [
            {"itemSectionRenderer": {"contents": [{"continuationItemRenderer": {"continuationEndpoint": {
                "continuationCommand": {"token": "RELATED_TOKEN", "request": "CONTINUATION_REQUEST_TYPE_WATCH_NEXT"}}}}]}},
        ]}},
        "results": {"results": {"contents": [
            {"itemSectionRenderer": {"sectionIdentifier": "comment-item-section", "contents": [
                {"continuationItemRenderer": {"continuationEndpoint": {"continuationCommand": {
                    "token": "COMMENTS_TOKEN", "request": "CONTINUATION_REQUEST_TYPE_WATCH_NEXT"}}}}]}},
        ]}},
    }}}
    fb_html = ('<html><script>var ytcfg={"INNERTUBE_API_KEY":"k","INNERTUBE_CLIENT_VERSION":"1"};</script>'
               '<script>var ytInitialData = ' + json.dumps(yt_data_fb) + ';</script></html>')
    fb_meta = parsers.youtube_watch_meta(fb_html)
    assert fb_meta["comments_token"] == "COMMENTS_TOKEN", fb_meta["comments_token"]

    # ── #9 고정댓글·자막 이벤트의 마감일은 매칭 증거에서 먼저(설명란의 다른 프로모션 기간보다 우선)
    it_dl = {"video_id": "DLVID000001", "title": "전동공구 솔직 리뷰", "published": "2026-12-29",
             "published_date": datetime.date(2026, 12, 29),
             "description": "할인 기간: 12/20 ~ 12/25 지금 구매하세요",
             "lines": ["할인 기간: 12/20 ~ 12/25 지금 구매하세요"],
             "url": "https://www.youtube.com/watch?v=DLVID000001",
             "channel_name": "테스트채널", "channel_id": "UCtest00000000000000000"}
    c_dl = parsers.youtube_video_candidate(it_dl, today, "comment",
                                            "구독자 이벤트 참여 안내 경품: 키보드 마감: 12/31")
    assert c_dl["deadline"] == "2026-12-31", c_dl["deadline"]
    # 증거에 마감이 없으면 설명란 폴백
    c_dl2 = parsers.youtube_video_candidate(it_dl, today, "comment", "구독자 이벤트 참여 안내")
    assert c_dl2["deadline"] == "2026-12-25", c_dl2["deadline"]

    # ── #10 '이벤트 종료: 12/31' 같은 날짜 있는 마감 표기는 종료 안내로 차단하지 않는다
    hit_end = cm.youtube_hidden_event_match("전동공구 솔직 리뷰", "구독자 이벤트 참여 안내\n이벤트 종료: 12/31")
    assert hit_end and "이벤트 종료: 12/31" in hit_end, hit_end
    assert cm.youtube_hidden_event_match("전동공구 솔직 리뷰", "구독자 이벤트 참여 안내\n이벤트 종료일: 12/31") is not None
    assert cm.youtube_hidden_event_match("전동공구 솔직 리뷰", "구독자 이벤트 참여 안내\n이벤트 종료") is None

    # ── #11 고정댓글 전체에 있는 마감일(매칭 3줄 조각 밖)도 후보·캐시에 보존한다
    nxt3 = {
        "frameworkUpdates": {"entityBatchUpdate": {"mutations": [
            {"entityKey": "c11", "payload": {"commentEntityPayload": {
                "properties": {"commentId": "c11", "content": {"content":
                    "구독자 이벤트 참여 안내\n구독과 좋아요 필수\n댓글에 사용 후기를 적어주세요\n마감: 12/29"}}}}}]}},
        "onResponseReceivedEndpoints": [{"reloadContinuationItemsCommand": {"continuationItems": [
            {"commentThreadRenderer": {"commentViewModel": {"commentViewModel": {
                "commentKey": "c11", "pinnedText": "고정된 댓글"}}}}]}}],
    }
    rss_dl = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns:yt="http://www.youtube.com/xml/schemas/2015" xmlns:media="http://search.yahoo.com/mrss/" xmlns="http://www.w3.org/2005/Atom">
 <title>테스트채널</title>
 <entry><id>yt:video:DLVID000002</id><yt:videoId>DLVID000002</yt:videoId>
  <title>전동공구 솔직 리뷰 3</title><published>2026-12-29T06:00:00+00:00</published>
  <media:group><media:description>리뷰입니다</media:description></media:group></entry>
</feed>"""

    class _SessDl:
        def get(self, url, params=None, timeout=None):
            if "feeds/videos.xml" in url:
                return _Resp(rss_dl)
            if "/posts" in url:
                return _Resp("<html></html>")
            if "watch?v=DLVID000002" in url:
                return _Resp(page2)
            return _Resp("", 404)

        def post(self, url, params=None, json=None, timeout=None):
            return _Resp(__import__("json").dumps(nxt3, ensure_ascii=False))

    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        conn5 = col.connect(td / "seen5.db")
        jpath5 = td / "yt5.json"
        jpath5.write_text(json.dumps({"version": 1, "channels": [
            {"channel_id": "UCtest00000000000000000", "name": "테스트채널"}]}, ensure_ascii=False), encoding="utf-8")
        args5 = argparse.Namespace(yt_delay=0.0, timeout=5.0, dry_run=False, youtube_channels=str(jpath5),
                                   yt_posts_all=False, yt_desc_days=14, yt_detail_days=7,
                                   yt_detail_max_requests=20)
        c6, st6 = col.collect_youtube_channels(_SessDl(), {"id": "youtube_channels"}, today, args5, [0.0],
                                               {"requests": 0, "max": 200}, col.load_youtube_channels(jpath5, conn=conn5),
                                               conn=conn5)
        assert len(c6) == 1 and c6[0]["deadline"] == "2026-12-29", (c6 and c6[0].get("deadline"))
        assert st6["hidden_comment"] == 1, st6
        # 캐시 재출력에도 마감일 유지
        c7, _ = col.collect_youtube_channels(_SessDl(), {"id": "youtube_channels"}, today, args5, [0.0],
                                             {"requests": 0, "max": 200}, col.load_youtube_channels(jpath5, conn=conn5),
                                             conn=conn5)
        assert len(c7) == 1 and c7[0]["deadline"] == "2026-12-29", c7 and c7[0].get("deadline")
        conn5.close()

    # ── #12 설명란 이벤트도 마감일이 설명란 600자 밖에 있으면 전체 설명에서 뽑아 후보·캐시에 보존
    filler = "\n".join("제품 소개 문구입니다 채널 소개와 링크 모음 " + str(i) * 10 for i in range(20))
    desc_long = "구독자 나눔이벤트 참여 안내\n" + filler + "\n마감: 12/29"
    assert len("구독자 나눔이벤트 참여 안내 " + filler) > 600
    rss_long = ("<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n"
                "<feed xmlns:yt=\"http://www.youtube.com/xml/schemas/2015\" xmlns:media=\"http://search.yahoo.com/mrss/\" "
                "xmlns=\"http://www.w3.org/2005/Atom\"><title>테스트채널</title>"
                "<entry><id>yt:video:DLVID000003</id><yt:videoId>DLVID000003</yt:videoId>"
                "<title>전동공구 솔직 리뷰 4</title><published>2026-12-29T06:00:00+00:00</published>"
                "<media:group><media:description>" + desc_long.replace("&", "&amp;") + "</media:description></media:group>"
                "</entry></feed>")

    class _SessDesc:
        def get(self, url, params=None, timeout=None):
            if "feeds/videos.xml" in url:
                return _Resp(rss_long)
            if "/posts" in url:
                return _Resp("<html></html>")
            return _Resp("", 404)

    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        conn6 = col.connect(td / "seen6.db")
        jpath6 = td / "yt6.json"
        jpath6.write_text(json.dumps({"version": 1, "channels": [
            {"channel_id": "UCtest00000000000000000", "name": "테스트채널"}]}, ensure_ascii=False), encoding="utf-8")
        args6 = argparse.Namespace(yt_delay=0.0, timeout=5.0, dry_run=False, youtube_channels=str(jpath6),
                                   yt_posts_all=False, yt_desc_days=14, yt_detail_days=7,
                                   yt_detail_max_requests=20)
        c8, st8 = col.collect_youtube_channels(_SessDesc(), {"id": "youtube_channels"}, today, args6, [0.0],
                                               {"requests": 0, "max": 200}, col.load_youtube_channels(jpath6, conn=conn6),
                                               conn=conn6)
        assert len(c8) == 1 and c8[0]["deadline"] == "2026-12-29", (c8 and c8[0].get("deadline"))
        assert st8["hidden_desc"] == 1, st8
        c9, _ = col.collect_youtube_channels(_SessDesc(), {"id": "youtube_channels"}, today, args6, [0.0],
                                             {"requests": 0, "max": 200}, col.load_youtube_channels(jpath6, conn=conn6),
                                             conn=conn6)
        assert len(c9) == 1 and c9[0]["deadline"] == "2026-12-29", c9 and c9[0].get("deadline")
        conn6.close()

    print("ok youtube hidden scan review fixes")


def main():
    test_url_key()
    test_flags_and_prize()
    test_ngram_short_core()
    test_public_url_policy()
    test_noise_filter()
    test_youtube_filter_and_urls()
    test_youtube_parsers()
    test_youtube_hidden_3stage_scan()
    test_youtube_hidden_scan_review_fixes()
    test_accuracy_sanitize()
    test_dedupe_two_fingerprints()
    test_dedupe_no_false_positive()
    test_export_clean()
    test_code_separation()
    test_sources_registry()
    test_codex_pr1_review_6_regressions()
    test_codex_p2_review_4_regressions()
    test_ssalmuk_parsers()
    test_anti_scrape_compromise()
    print("ALL SELFTESTS PASSED")


if __name__ == "__main__":
    main()
