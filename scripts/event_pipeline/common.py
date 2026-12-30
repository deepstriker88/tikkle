# -*- coding: utf-8 -*-
"""event_pipeline 공통 유틸 — 객관적 정규화·분류·공개 URL 정책만 포함 (0토큰).

* 이 파일에는 개인정보·개인 전용 규정(명의/연락처/제외 기관 규칙 등)이 들어가지 않는다.
"""
from __future__ import annotations

import datetime
import hashlib
import html
import json
import re
import unicodedata
from pathlib import Path
from urllib.parse import urlparse, parse_qs

KST = datetime.timezone(datetime.timedelta(hours=9))

# ──────────────────────────────────────────────────────────────
# 시각
# ──────────────────────────────────────────────────────────────
def now_kst() -> datetime.datetime:
    return datetime.datetime.now(KST)


def today_kst() -> datetime.date:
    return now_kst().date()


# ──────────────────────────────────────────────────────────────
# 텍스트 정규화
# ──────────────────────────────────────────────────────────────
def looks_mojibake(s) -> bool:
    """UTF-8 바이트를 latin-1 로 잘못 읽어 깨진 문자열인지.

    한글 UTF-8 3바이트가 ê°€ ì£¼ 처럼 'ì/í/î/ï/ë/ê/ð' + 연속바이트(U+0080~U+00BF) 쌍으로 보이는 패턴을 잡는다.
    (가운뎃점 '·' U+00B7 같은 정상 문자 하나만으로는 잡지 않는다.)
    """
    return bool(re.search(r"[ìíîïëêð][\u0080-\u00bf]", str(s or "")))


def fix_mojibake(s) -> str:
    t = str(s or "")
    if not t or not looks_mojibake(t):
        return t
    try:
        return t.encode("latin-1").decode("utf-8")
    except Exception:
        return t


def clean(s) -> str:
    if s is None:
        return ""
    s = html.unescape(str(s))
    if looks_mojibake(s):
        s = fix_mojibake(s)
    return " ".join(s.split()).strip()


def norm_nospace(s) -> str:
    s = unicodedata.normalize("NFKC", str(s or "")).lower()
    s = re.sub(r"\[[^\]]*\]", "", s)
    return re.sub(r"[^0-9a-z가-힣]+", "", s)


def norm_title(t) -> str:
    return norm_nospace(t)


def norm_org(o) -> str:
    s = unicodedata.normalize("NFKC", str(o or "")).lower()
    s = re.sub(r"\(.*?\)", "", s)
    s = re.sub(r"주식회사|\(주\)|㈜| Inc\.?| Corp\.?", "", s)
    return re.sub(r"[^0-9a-z가-힣]+", "", s)


def title_tokens(s) -> list[str]:
    s = unicodedata.normalize("NFKC", str(s or "")).lower()
    s = re.sub(r"[^0-9a-z가-힣]+", " ", s)
    return [w for w in s.split() if len(w) >= 2]


def title_core(title, org="") -> str:
    mt = re.split(r"\s*[—\|]\s*", str(title or ""))[0]
    on = norm_org(org)
    ot = set(title_tokens(org))
    kept = [w for w in title_tokens(mt) if w not in ot and (not on or norm_nospace(w) not in on)]
    c = norm_nospace(" ".join(kept))
    return c or norm_nospace(mt)


def make_ngrams(core: str, n: int = 10) -> list[str]:
    """1차 블로킹용 n-gram.

    * 10자 이상: 10-gram + 보조 3-gram(짧은 코어 이벤트와의 교집합용 — FN 완화)
    * 5~9자: 3글자 슬라이딩 n-gram
    * 2~4자: 2글자 슬라이딩 n-gram
    """
    core = re.sub(r"[^0-9a-z가-힣]", "", core or "")
    L = len(core)
    if L == 0:
        return []
    grams = set()
    if L >= n:
        grams.update(core[i:i + n] for i in range(L - n + 1))
    if L >= 5:
        grams.update(core[i:i + 3] for i in range(L - 2))
    elif L >= 2:
        grams.update(core[i:i + 2] for i in range(L - 1))
    return sorted(grams)


def make_ngrams_long(core: str, n: int = 10) -> list[str]:
    """notes 라인 매칭용(기존 10-gram 전용) — 10자 미만은 통짜 1개(4자 이상)."""
    core = re.sub(r"[^0-9a-z가-힣]", "", core or "")
    if len(core) < n:
        return [core] if len(core) >= 4 else []
    return sorted({core[i:i + n] for i in range(len(core) - n + 1)})


def ngram_hash(core: str, n: int = 10) -> list[str]:
    """개인 메모(notes) 쪽 n-그램은 평문을 저장하지 않고 해시만 보관한다."""
    return [hashlib.sha1(g.encode("utf-8")).hexdigest()[:16] for g in make_ngrams(core, n)]


def ngram_hash_long(core: str, n: int = 10) -> list[str]:
    """notes 라인(ref_ngrams) 전용 — 10-gram만(짧은 슬라이딩 gram 미포함)."""
    return [hashlib.sha1(g.encode("utf-8")).hexdigest()[:16] for g in make_ngrams_long(core, n)]


# ──────────────────────────────────────────────────────────────
# 같은 이벤트 판정 (중복 오탐 FP 방지)
# ──────────────────────────────────────────────────────────────
_MEDIA_WORDS = (("인스타그램", "인스타"), ("인스타", "인스타"), ("릴스", "릴스"),
                ("유튜브", "유튜브"), ("블로그", "블로그"))
_ROUND_UNIT = {"회차": "회", "차수": "차", "기수": "기", "월호": "호", "일차": "차"}
# 기관명에 붙어 있어도 서로 다른 기관인 행정구분 조각(경기도 vs 경기도교육청, 부산광역시 vs 부산광역시 북구)
_ADMIN_REMNANT = re.compile(
    r"^(?:교육청|교육지원청|소방서|경찰서|세무서|우체국|법원|검찰청|병원|대학교|대학|초등학교|중학교|고등학교|유치원|"
    r"[가-힣]{1,2}(?:특별시|광역시|도|시|군|구)|의회|시의회|도의회|구의회|군의회)")


def org_relation(a: str, b: str) -> str:
    """정규화 기관명 관계: same | prefix | unknown | different.

    '경기도' vs '경기도교육청', '부산광역시' vs '부산광역시 북구' 같은 4글자 접두 매칭은 쓰지 않는다.
    전체 일치(same) 또는 한쪽이 다른 쪽을 통째로 포함하되 뒤에 붙은 말이 행정구분(교육청·구·시 등)이
    아닐 때(prefix — 예: '강원특별자치도' ⊂ '강원특별자치도 비짓강원')만 기관 관련으로 본다.
    """
    a = a or ""
    b = b or ""
    if not a or not b:
        return "unknown"
    if a == b:
        return "same"
    if a in b:
        return "different" if _ADMIN_REMNANT.match(b[len(a):]) else "prefix"
    if b in a:
        return "different" if _ADMIN_REMNANT.match(a[len(b):]) else "prefix"
    return "different"


def title_discriminators(title) -> dict:
    """회차·편수·D-Day·매체 등 '다른 이벤트' 표지. {카테고리: 값집합}"""
    t = unicodedata.normalize("NFKC", str(title or "")).lower()
    g: dict = {}
    for m in re.finditer(
            r"(?:제\s*)?(\d+)\s*(회차|차수|기수|월호|일차|탄|회|차|기|호|편|화|주차)", t):
        unit = _ROUND_UNIT.get(m.group(2), m.group(2))
        g.setdefault(unit, set()).add(m.group(1))
    for m in re.finditer(r"(?<![a-z])ep\.?\s*(\d+)", t):
        g.setdefault("ep", set()).add(m.group(1))
    for m in re.finditer(r"(?<![a-z])day\s*[-.]?\s*(\d+)", t):
        g.setdefault("day", set()).add(m.group(1))
    for m in re.finditer(r"(?<![a-z0-9])d\s*[-–]?\s*(\d+)", t):
        g.setdefault("d", set()).add(m.group(1))
    media = {norm for w, norm in _MEDIA_WORDS if w in t}
    if media:
        g["media"] = media
    return g


def discriminator_conflict(t1, t2) -> bool:
    """두 제목이 같은 종류의 표지(회차·편수·매체 등)를 서로 다르게 가지면 다른 이벤트."""
    a, b = title_discriminators(t1), title_discriminators(t2)
    for k in a.keys() & b.keys():
        if a[k] != b[k]:
            return True
    return False


def char_bigram_dice(a, b) -> float:
    a = re.sub(r"[^0-9a-z가-힣]", "", unicodedata.normalize("NFKC", str(a or "")).lower())
    b = re.sub(r"[^0-9a-z가-힣]", "", unicodedata.normalize("NFKC", str(b or "")).lower())
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    A = {a[i:i + 2] for i in range(len(a) - 1)}
    B = {b[i:i + 2] for i in range(len(b) - 1)}
    if not A or not B:
        return 0.0
    return 2 * len(A & B) / (len(A) + len(B))


def _norm_contains(a, b) -> bool:
    if not a or not b:
        return False
    return (len(a) >= 6 and a in b) or (len(b) >= 6 and b in a)


def title_same_event(title1, org1, title2, org2, core1="", core2="") -> bool:
    """서로 다른 이벤트를 같은 이벤트로 오판하지 않으면서 같은 이벤트를 판정한다.

    * 기관: 정규화 전체 일치(same)/포함(prefix)만 인정. 다른 기관(different)이면 제목과 무관하게 False.
    * 회차(1탄/2탄)·편수(EP 4/5)·D-93·매체(블로그/유튜브)가 서로 다르면 다른 이벤트.
    * 같은 기관: 제목 완전일치·핵심 일치·포함·문자 bigram dice >= 0.65
    * 기관 포함 관계(prefix): 포함·핵심 일치 또는 dice >= 0.72
    * 한쪽 기관 비어 있음(unknown): 상대 기관명이 제목에 드러나고 유사도가 충분할 때만.
      양쪽 다 비면 제목 완전일치·핵심 일치·포함 또는 dice >= 0.88.
    """
    a, b = norm_org(org1), norm_org(org2)
    rel = org_relation(a, b)
    if rel == "different":
        return False
    if discriminator_conflict(title1, title2):
        return False
    n1, n2 = norm_title(title1), norm_title(title2)
    c1 = core1 or title_core(title1, org1)
    c2 = core2 or title_core(title2, org2)
    exact = bool(n1) and n1 == n2
    contains = _norm_contains(n1, n2)
    core_eq = bool(c1) and c1 == c2 and len(c1) >= 4
    dice = char_bigram_dice(n1, n2)
    if rel == "same":
        return exact or core_eq or contains or dice >= 0.65
    if rel == "prefix":
        return exact or core_eq or contains or dice >= 0.72
    # unknown agency
    if a and len(a) >= 2 and (a in n2 or a in c2):
        return exact or core_eq or contains or dice >= 0.60
    if b and len(b) >= 2 and (b in n1 or b in c1):
        return exact or core_eq or contains or dice >= 0.60
    if not a and not b:
        return exact or core_eq or contains or dice >= 0.88
    return False


# ──────────────────────────────────────────────────────────────
# 날짜
# ──────────────────────────────────────────────────────────────
_RE_FULL = re.compile(r"(20\d{2})\s*[-./년]\s*(\d{1,2})\s*[-./월]\s*(\d{1,2})")
_RE_MD = re.compile(r"(?<!\d)(\d{1,2})\s*[/월.]\s*(\d{1,2})\s*일?(?!\d)")


def parse_date(s, today: datetime.date | None = None) -> str:
    if not s:
        return ""
    if isinstance(s, (datetime.date, datetime.datetime)):
        return s.strftime("%Y-%m-%d")
    today = today or today_kst()
    t = str(s).strip()
    m = _RE_FULL.search(t)
    if m:
        try:
            return datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3))).isoformat()
        except ValueError:
            return ""
    m = _RE_MD.search(t)
    if m:
        mm, dd = int(m.group(1)), int(m.group(2))
        if 1 <= mm <= 12 and 1 <= dd <= 31:
            yy = today.year
            if mm < today.month - 5:
                yy += 1
            try:
                return datetime.date(yy, mm, dd).isoformat()
            except ValueError:
                return ""
    return ""


def to_date(s) -> datetime.date | None:
    try:
        return datetime.date.fromisoformat(str(s)[:10])
    except Exception:
        return None


# ──────────────────────────────────────────────────────────────
# URL 정규화 키
# ──────────────────────────────────────────────────────────────
def url_key(u) -> str | None:
    if not u:
        return None
    u = str(u).strip().rstrip(").,;]'\"")
    if not u.startswith(("http://", "https://")):
        return None
    try:
        p = urlparse(u)
    except Exception:
        return None
    host = (p.netloc or "").lower().removeprefix("www.").removeprefix("m.")
    path = p.path or ""
    q = parse_qs(p.query)
    # 도메인은 host 점 경계로만 판정한다(evilinstagram.com 같은 도메인이 통과하지 않도록).
    if host_is(host, "instagram.com"):
        m = re.match(r"/(?:p|reels?|tv)/([A-Za-z0-9_-]+)", path)
        if m:
            return "ig:" + m.group(1)
    if host_is(host, "youtube.com"):
        if q.get("v"):
            return "yt:" + q["v"][0][:11]
        m = re.search(r"/(?:shorts|embed|live)/([A-Za-z0-9_-]{11})", path)
        if m:
            return "yt:" + m.group(1)
        m = re.match(r"/post/([A-Za-z0-9_-]+)", path)
        if m:
            return "ytpost:" + m.group(1)
    if host == "youtu.be":
        m = re.match(r"/([A-Za-z0-9_-]{11})", path)
        if m:
            return "yt:" + m.group(1)
    if host_is(host, "blog.naver.com"):
        m = re.match(r"/([A-Za-z0-9_-]+)/(\d+)", path)
        if m:
            return f"blog:{m.group(1).lower()}/{m.group(2)}"
        if "PostView.naver" in path and q.get("blogId") and q.get("logNo"):
            return f"blog:{q['blogId'][0].lower()}/{q['logNo'][0]}"
    if host == "form.naver.com":
        m = re.match(r"/(?:response|apply)/([A-Za-z0-9_-]+)", path)
        if m:
            return "nform:" + m.group(1)
    if host == "docs.google.com":
        m = re.match(r"/forms/d/e/([A-Za-z0-9_-]+)", path)
        if m:
            return "gform:" + m.group(1)
    if host == "forms.gle":
        m = re.match(r"/([A-Za-z0-9_-]+)", path)
        if m:
            return "gform:gle:" + m.group(1)
    if not host:
        return None
    path = re.sub(r"/+$", "", path) or "/"
    track = ("utm_", "fbclid", "gclid", "igshid", "mc_cid", "mc_eid", "naver_source")
    qs = []
    for k in sorted(q):
        lk = k.lower()
        if any(lk == t or lk.startswith(t) for t in track):
            continue
        for v in q[k]:
            qs.append(f"{k}={v}")
    qstr = ("?" + "&".join(qs)) if qs else ""
    return f"web:{host}{path}{qstr}"


# 집계·커뮤니티·블로그·단축링크 (공식 원문 아님 → 공개 export 차단)
AGGREGATOR_HOSTS = (
    "modumoai.com", "freeticket.co.kr", "eventmoa.net", "yuvent.co.kr", "0jja.com",
    "eungcheon.com", "todayjupjup.com", "jupda.com", "eventhouse.kr", "rewardrank.co.kr",
    "ssulbox.com", "yoochane.kr", "eventro.kr", "hanpun.xyz", "ddalkak.work",
    "today-joopjoop-bsi.pages.dev", "event.nalmada.net", "jupjup.app", "cardmatch.kr",
    "cardtyranno.com", "getggulggeok.com", "benefitmadang.com", "suto.co.kr",
    "muse-tip.pages.dev", "minmax10.com", "gogyeon.com", "silsuryung.com", "jjujju.com",
    "semoapptech.com", "bapdodi.cloud", "today-event-news.blogspot.com",
    "events.kr", "moadeuk.com", "rafflepan.com", "donzomyo.kr", "mygiftmoa.com", "zoob.tistory.com",
    "ssalmuk.com",
    "blogspot.com", "blogger.com", "tistory.com", "brunch.co.kr", "velog.io",
    "google.com", "search.naver.com", "naver.me", "buly.kr", "bit.ly", "t.co",
    "linktr.ee", "litt.ly", "threads.net", "threads.com", "x.com", "twitter.com",
    "facebook.com", "cafe.naver.com", "band.us", "linkedin.com", "tiktok.com",
)


def url_host(u) -> str:
    try:
        return (urlparse(str(u or "")).netloc or "").lower().removeprefix("www.")
    except Exception:
        return ""


def host_is(host, domain: str) -> bool:
    """도메인 점 경계 일치. evilnaver.com 이 naver.com 으로 통과하지 않도록 한다."""
    h = (host or "").lower().rstrip(".")
    d = (domain or "").lower().rstrip(".")
    return h == d or h.endswith("." + d)


def is_aggregator_url(u) -> bool:
    h = url_host(u)
    return any(h == a or h.endswith("." + a) for a in AGGREGATOR_HOSTS)


def is_weak_link(u) -> bool:
    if not u:
        return True
    u = str(u).strip()
    if not u.startswith(("http://", "https://")):
        return True
    h = url_host(u)
    if "google.com/search" in u or "search.naver.com" in u:
        return True
    if host_is(h, "instagram.com") and not re.search(r"/(p|reel|reels|tv)/", u):
        return True
    if (host_is(h, "youtube.com") or h == "youtu.be") and not (
        re.search(r"(/watch|/shorts/|/live/|/embed/|/post/)", u) or h == "youtu.be"
    ):
        return True
    if host_is(h, "blog.naver.com") and not re.search(r"blog\.naver\.com/[A-Za-z0-9_-]+/\d+", u):
        return True
    return is_aggregator_url(u)


def official_url_kind(u) -> str | None:
    """공식 원문 URL 이면 플랫폼 키(instagram/youtube/blog/survey/official_web), 아니면 None."""
    if not u or not str(u).startswith(("http://", "https://")):
        return None
    try:
        p = urlparse(str(u))
    except Exception:
        return None
    host = (p.netloc or "").lower().removeprefix("www.")
    path = p.path or ""
    if host_is(host, "instagram.com"):
        return "instagram" if re.search(r"/(p|reels?|tv)/[A-Za-z0-9_-]+", path) else None
    if host_is(host, "youtube.com") or host == "youtu.be":
        # 유튜브 영상(watch/shorts/live/embed) + 채널 게시물(post)을 공식 원문으로 인정
        ok = bool(re.search(r"(/watch|/shorts/|/live/|/embed/|/post/)", path)) or host == "youtu.be"
        return "youtube" if ok else None
    if host in ("blog.naver.com", "m.blog.naver.com"):
        return "blog" if re.match(r"^/[A-Za-z0-9_-]+/\d+", path) else None
    if host == "form.naver.com":
        return "survey" if re.search(r"/(response|apply)/[A-Za-z0-9_-]+", path) else None
    if host == "docs.google.com":
        return "survey" if "/forms/" in path else None
    if host in ("forms.gle", "forms.cloud.microsoft", "smore.im", "tally.so", "walla.my", "form.jotform.com"):
        return "survey"
    deny = (
        "modumoai.com", "freeticket.co.kr", "eventmoa.net", "yuvent.co.kr", "0jja.com",
        "eungcheon.com", "todayjupjup.com", "jupda.com", "eventhouse.kr", "rewardrank.co.kr",
        "ssulbox.com", "yoochane.kr", "eventro.kr", "hanpun.xyz", "ddalkak.work",
        "today-joopjoop-bsi.pages.dev", "event.nalmada.net", "jupjup.app", "cardmatch.kr",
        "cardtyranno.com", "getggulggeok.com", "benefitmadang.com", "suto.co.kr",
        "muse-tip.pages.dev", "minmax10.com", "gogyeon.com", "silsuryung.com", "jjujju.com",
        "semoapptech.com", "bapdodi.cloud", "today-event-news.blogspot.com", "events.kr", "moadeuk.com",
        "rafflepan.com", "donzomyo.kr", "mygiftmoa.com", "ssalmuk.com", "blogspot.com",
        "blogger.com", "tistory.com", "brunch.co.kr", "velog.io", "google.com",
        "search.naver.com", "naver.me", "buly.kr", "bit.ly", "t.co", "linktr.ee", "litt.ly",
        "threads.net", "threads.com", "x.com", "twitter.com", "facebook.com",
        "cafe.naver.com", "band.us", "linkedin.com", "tiktok.com",
    )
    if any(host == d or host.endswith("." + d) for d in deny):
        return None
    if host.endswith((".go.kr", ".or.kr", ".ac.kr", ".re.kr", ".mil.kr", ".sc.kr")):
        return "official_web"
    if "." in host and re.match(r"^[a-z0-9.-]+$", host):
        return "official_web"
    return None


PUBLIC_PLATFORMS = {"인스타이벤트": "instagram", "유튜브이벤트": "youtube",
                    "블로그이벤트": "blog", "설문퀴즈": "survey"}


# ──────────────────────────────────────────────────────────────
# 경품 금액·유형 (객관적 사실)
# ──────────────────────────────────────────────────────────────
_AMOUNT_RE = re.compile(r"([0-9][0-9,\.]*)\s*(만|천)?\s*원")
REAL_KW = [
    "키보드", "스피커", "마우스", "이어폰", "헤드폰", "헤드셋", "태블릿", "제습함", "전기포트",
    "청소기", "가습기", "공구함", "함마드릴", "고압세척기", "충전기", "보조배터리", "거치대",
    "마이크", "조명", "화장품", "립밤", "굿즈", "의류", "키캡", "텀블러", "파우치", "드라이버",
    "포토카드", "일력", "달력", "리조트", "숙박", "예매권", "초대권", "카메라", "필름카메라",
    "세정제", "방향제", "타월", "캠핑", "버너", "랜턴", "허브", "스탠드", "모니터", "노트북",
    "핸드폰", "가전", "드론", "자전거", "유모차", "매트", "베개", "이불",
]
FOOD_KW = [
    "커피", "아메리카노", "라떼", "도넛", "케이크", "치킨", "피자", "버거", "밀크티", "음료",
    "베이커리", "아이스크림", "배스킨", "투썸", "스타벅스", "메가커피", "메가MGC", "컴포즈",
    "배달", "상품권", "기프티콘", "포인트", "네이버페이", "쿠폰", "교환권", "금액권",
    "기프트카드", "해피콘", "문화상품권", "온누리", "파리바게뜨", "요아정", "맘스터치", "버거킹",
    "교촌", "BHC", "굽네", "도미노", "빙그레", "하겐다즈", "요거트", "스무디", "생크림", "육포",
    "샌드위치", "떡볶이", "그릭", "초콜릿", "스초생",
]


def max_amount(text) -> float | None:
    if not text:
        return None
    vals = []
    for m in _AMOUNT_RE.finditer(str(text)):
        try:
            num = float(m.group(1).replace(",", ""))
        except ValueError:
            continue
        unit = m.group(2)
        vals.append(num * 10000 if unit == "만" else num * 1000 if unit == "천" else num)
    return max(vals) if vals else None


def prize_type_of(text: str) -> str:
    """5만원이하(비과세) / 5만원초과 / 실물(금액확인필요) / 금액미표기(모호)"""
    t = str(text or "")
    amt = max_amount(t)
    has_real = ("⚠" in t) or ("실물" in t) or any(k in t for k in REAL_KW)
    if amt is not None and amt > 50000:
        return "5만원초과"
    if amt is not None and amt <= 50000:
        if ("⚠" in t or "실물" in t) and amt < 1000:
            return "실물(금액확인필요)"
        return "5만원이하(비과세)"
    if has_real:
        return "실물(금액확인필요)"
    if any(k in t for k in FOOD_KW):
        return "5만원이하(비과세)"
    return "금액미표기(모호)"


def parse_winner_count(text) -> int | None:
    t = str(text or "")
    pats = [r"[×xX]\s*([0-9][0-9,]*)\s*명", r"\(\s*([0-9][0-9,]*)\s*명",
            r"([0-9][0-9,]*)\s*명\s*(?:추첨|당첨|에게|한정|선착순|이상)",
            r"총\s*([0-9][0-9,]*)\s*명", r"당첨\s*([0-9][0-9,]*)\s*명",
            r"(?<![0-9,])([0-9][0-9,]*)\s*명"]
    for p in pats:
        m = re.search(p, t)
        if m:
            try:
                val = int(m.group(1).replace(",", ""))
            except ValueError:
                continue
            if val > 0:
                return val
    return None


# ──────────────────────────────────────────────────────────────
# 객관적 참여 조건 플래그 (로그인·태그·스토리·유료 등)
# ──────────────────────────────────────────────────────────────
def strip_negation(t: str) -> str:
    t = str(t or "")
    t = re.sub(
        r"(?:로그인|회원가입|본인인증|앱\s*설치|구매|결제|유료|예약|방문)\s*(?:이|가|은|는)?\s*"
        r"(?:없이|없음|불필요|필수\s*아님|필요\s*없)",
        " ", t)
    t = re.sub(r"무로그인|비로그인|로그인\s*불필요|가입\s*없이|가입없이|구매\s*없이|앱\s*없이|결제\s*없이", " ", t)
    return t


RE_LOGIN = re.compile(
    r"(?:네이버|카카오|구글|회원|간편|공공|아이디)\s*로그인|로그인\s*(?:후|필요|필수|해야|하고)|"
    r"회원\s*전용|국민신문고|간편인증|공동인증서|소통24|국민생각함|엠보팅|모두의\s*소통|modu\.go\.kr|"
    r"본인\s*인증|실명\s*인증|휴대폰\s*인증|SMS\s*인증|문자\s*인증", re.I)
RE_FEE = re.compile(
    r"유료\s*(?:회원|가입|결제|구독|이용|서비스)?|참가비|멤버십\s*(?:가입|가입자|전용|필수)|구독료|"
    r"유료\s*클럽|구매\s*(?:후|인증|자|내역|시|필수|고객)|결제\s*(?:후|시|인증|필수)|영수증\s*인증|"
    r"회원\s*가입|회원가입|신규\s*가입|가입\s*후|가입\s*필수|앱\s*설치|앱설치|예약\s*(?:후|필수)|"
    r"방문\s*(?:인증|필수|후)|계좌\s*개설|배송비", re.I)
RE_STORY = re.compile(
    r"스토리\s*(?:공유|업로드|게시|에\s*공유)|리그램|리포스트|피드\s*(?:게시|업로드)|"
    r"해시태그\s*(?:와|과)?\s*(?:함께\s*)?(?:게시|업로드|작성)|인증샷\s*(?:게시|업로드)|"
    r"(?:게시물|사진)\s*(?:게시|업로드)\s*(?:필수|후)", re.I)
RE_TAG = re.compile(
    r"(?:친구|지인|팔로워|회원)\s*(?:2|두|세|3)\s*명|(?:2|두|세|3)\s*명\s*(?:이상\s*)?(?:태그|멘션)|"
    r"2명\s*이상|두\s*명\s*(?:이상\s*)?태그|@\S+\s*(?:와|과)?\s*@\S+\s*(?:태그|멘션)", re.I)
RE_REGION = re.compile(
    r"거주(?:자|민|하는|하시는)|관내\s*(?:주민|거주|시민|구민|학생)?|구민|군민|도민|"
    r"(?:시민|학생|교직원|임직원|교사|사업자|소상공인|가입자|입주민|학부모)\s*(?:만|대상|한정)|"
    r"청소년\s*(?:대상|만)|어린이\s*(?:대상|만)|(?:초등|중등|고등)\s*학생|대학생|재학생", re.I)
RE_ANYONE = re.compile(r"전국\s*누구나|누구나\s*참여|누구나\s*응모|전\s*국민")
RE_REGION_LIMIT = re.compile(
    r"(?:[가-힣]{2,8}(?:특별시|광역시|교육청|시|군|구|도))?\s*"
    r"(?:거주자|거주\s*주민|관내\s*주민|구민|군민|도민|시민|초등\s*학생|중등\s*학생|고등\s*학생|"
    r"대학생|재학생|교직원|임직원|사업자|소상공인|가입자|입주민|학부모)"
)
RE_CAPTCHA = re.compile(r"보안\s*문자|캡차|captcha|reCAPTCHA", re.I)
RE_AI_FORBIDDEN = re.compile(
    r"AI\s*(?:대리|작성|응답)[^.]{0,15}(?:금지|무효)|자동\s*(?:입력|응답|제출)[^.]{0,10}(?:금지|무효)|"
    r"moaform\.com|모아폼[^.]{0,10}금지|surveys\.kr", re.I)
RE_GAME = re.compile(r"게임\s*(?:참여|하기|플레이)|미로\s*탈출|숨은\s*그림|짝\s*맞|카드\s*뒤집|퍼즐|룰렛|랜덤\s*박스", re.I)


def detect_flags(text: str) -> list[str]:
    """객관적 참여 조건 플래그: login, fee, story, tag, region, captcha, ai_forbidden, game"""
    raw = str(text or "")
    t = strip_negation(raw)
    flags = []
    if RE_LOGIN.search(t):
        flags.append("login")
    if RE_FEE.search(t):
        flags.append("fee")
    if RE_STORY.search(t):
        flags.append("story")
    if RE_TAG.search(t):
        flags.append("tag")
    if RE_REGION.search(t) and not RE_ANYONE.search(raw):
        flags.append("region")
    if RE_CAPTCHA.search(t):
        flags.append("captcha")
    if RE_AI_FORBIDDEN.search(t):
        flags.append("ai_forbidden")
    if RE_GAME.search(t):
        flags.append("game")
    return flags


def region_limit_of(text: str) -> str | None:
    raw = str(text or "")
    if not RE_REGION.search(strip_negation(raw)) or RE_ANYONE.search(raw):
        return None
    m = RE_REGION_LIMIT.search(strip_negation(raw))
    return clean(m.group(0))[:40] if m else None


# ──────────────────────────────────────────────────────────────
# 매체 분류
# ──────────────────────────────────────────────────────────────
IG_RE = re.compile(r"인스타|릴스|reels", re.I)
YT_RE = re.compile(r"유튜브|youtube|구독", re.I)
BL_RE = re.compile(r"블로그|이웃\s*(?:추가|맺기)", re.I)


def classify_media(cand: dict, url: str) -> str:
    hint = cand.get("media_hint")
    if hint in ("인스타이벤트", "유튜브이벤트", "블로그이벤트", "설문퀴즈"):
        return hint
    k = url_key(url) or ""
    if k.startswith("ig:"):
        return "인스타이벤트"
    if k.startswith("yt:"):
        return "유튜브이벤트"
    if k.startswith("blog:"):
        return "블로그이벤트"
    text = " ".join(str(v) for v in [cand.get("channel"), cand.get("how"), cand.get("extra", ""), cand.get("note")] if v)
    if IG_RE.search(text):
        return "인스타이벤트"
    if YT_RE.search(text):
        return "유튜브이벤트"
    if BL_RE.search(text):
        return "블로그이벤트"
    return "설문퀴즈"


def fp_title_hash(agency_norm: str, ngrams: list[str]) -> str:
    h = hashlib.sha1()
    h.update((agency_norm or "").encode("utf-8"))
    h.update(b"|")
    h.update("|".join(ngrams).encode("utf-8"))
    return h.hexdigest()


def dday_of(deadline: str, today: datetime.date) -> int | None:
    d = to_date(deadline)
    if not d:
        return None
    return (d - today).days


def dday_label(d: int | None) -> str:
    if d is None:
        return ""
    if d == 0:
        return "D-DAY"
    return f"D-{d}" if d > 0 else f"D+{abs(d)}"


# ──────────────────────────────────────────────────────────────
# 공개 텍스트 정제 (개인정보·내부 마커 제거)
# ──────────────────────────────────────────────────────────────
_RE_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_RE_PHONE = re.compile(r"(?<!\d)(?:010[-.\s]?\d{4}[-.\s]?\d{4}|0\d{1,2}[-.\s]\d{3,4}[-.\s]\d{4})(?!\d)")
_RE_URL = re.compile(r"https?://\S+")


def sanitize_text(s, max_len: int = 0) -> str:
    t = clean(s)
    t = _RE_EMAIL.sub("", t)
    t = _RE_PHONE.sub("", t)
    t = re.sub(r"\(\s*[,/·\s]*\)", "", t)  # 이메일 제거 후 빈 괄호 정리
    t = re.sub(r"\s*[/·]\s*(?=[/·]|$)", "", t)
    t = re.sub(r"⚠\S*", "", t)  # 내부 경고 마커 제거
    t = re.sub(r"\s+", " ", t).strip(" ·|/-—")
    if max_len and len(t) > max_len:
        t = t[:max_len].rstrip() + "…"
    return t


# ──────────────────────────────────────────────────────────────
# 공개 금지 문자열(public_denylist.json) — 개인정보·내부 이력 제거
# ──────────────────────────────────────────────────────────────
DENYLIST_DEFAULT = Path(__file__).resolve().parent / "public_denylist.json"
ORG_ALLOWED_FIELDS = ("agency", "title", "prize")


class Deny:
    """public_denylist.json 기반 개인정보·내부이력 문자열 제거·검출.

    * personal_literals / internal_rule_literals / regex 로 검사
    * public_fact_exceptions(공개 채널명처럼 이벤트 자체의 공개 사실인데 개인 이름과 문자열이 겹치는 경우)는
      검사 전에 마스킹해 개인 이름과 구분한다.
    """

    def __init__(self, path: Path | str = DENYLIST_DEFAULT):
        d = json.loads(Path(path).read_text(encoding="utf-8"))
        self.path = str(path)
        self.personal = list(d.get("personal_literals") or [])
        self.internal = list(d.get("internal_rule_literals") or [])
        self.org_terms = list(d.get("org_terms_allowed_in_agency_title_prize") or [])
        self.exceptions = list(d.get("public_fact_exceptions") or [])
        self.regexes = [re.compile(p) for p in (d.get("regex") or [])]

    def _mask(self, t: str) -> str:
        for i, ex in enumerate(self.exceptions):
            if ex and ex in t:
                t = t.replace(ex, f"\u0001{i}\u0001")
        return t

    def _unmask(self, t: str) -> str:
        for i, ex in enumerate(self.exceptions):
            t = t.replace(f"\u0001{i}\u0001", ex)
        return t

    def text_violations(self, text: str) -> list[str]:
        masked = self._mask(str(text or ""))
        hits = [f"personal:{w}" for w in self.personal if w in masked]
        hits += [f"internal:{w}" for w in self.internal if w in masked]
        for rx in self.regexes:
            for m in rx.finditer(masked):
                hits.append(f"regex:{m.group(0)[:40]}")
        return hits

    def item_violations(self, item: dict) -> list[str]:
        hits = []
        for k, v in item.items():
            if not isinstance(v, str):
                continue
            hits += [f"{k}:{h}" for h in self.text_violations(v)]
            if k not in ORG_ALLOWED_FIELDS:
                hits += [f"{k}:org:{w}" for w in self.org_terms if w in v and w not in self.exceptions]
        return hits

    def strip_from(self, s: str, include_org: bool = False) -> str:
        t = self._mask(str(s or ""))
        # 괄호 안에 금지 문자열(개인 응모 시도·중단·이름·핸들 메모)이 있으면 괄호 통째로 제거
        def _drop_bad_paren(m):
            inner = m.group(0)
            if any(w in inner for w in self.personal + self.internal) or any(rx.search(inner) for rx in self.regexes):
                return " "
            return inner
        if "(" in t and ")" in t:
            t = re.sub(r"\([^()]*\)", _drop_bad_paren, t)
        for w in self.personal + self.internal:
            if w in t:
                t = t.replace(w, "")
        if include_org:
            for w in self.org_terms:
                if w in t:
                    t = t.replace(w, "")
        t = self._unmask(t)
        t = re.sub(r"\(\s*[,/·\s]*\)", "", t)
        t = re.sub(r"\s+", " ", t)
        t = re.sub(r"(?:\s*[→·|/,;—–-])+\s*$", "", t)
        t = re.sub(r"^\s*(?:[→·|/,;—–-]\s*)+", "", t)
        return t.strip()


def load_deny() -> Deny:
    return Deny(DENYLIST_DEFAULT)


# ──────────────────────────────────────────────────────────────
# 노이즈(무경품 행정설문·뉴스 오탐·마감미표기 저품질·기관명 깨짐) 차단
# 2026-12-26: tikkle 에 '개인정보 수집 및 보유 최소화 방안 설문'(산림청, 무경품) 같은
# 비이벤트가 적재된 뒤, 재발 방지를 위해 수집·시드·export 공용 게이트로 추가.
# 수집 단계에서 걸러 적재하지 않되, 이미 들어간 행도 export 에서 한 번 더 걸러 공개를 막는다.
# ──────────────────────────────────────────────────────────────
_PLACEHOLDER_PRIZE_RE = re.compile(
    r"^(?:|none|null|미표기|없음|경품|경품\s*추첨|추첨|선물|링크에서\s*확인|원문\s*확인|"
    r"경품\s*상세\s*원문\s*확인|경품\s*상세|공지\s*확인|별도\s*공지|추후\s*공지|미정|"
    r".*공지에\s*없음.*)$", re.I)
_REWARD_SIGNAL_RE = re.compile(
    r"커피|아메리카노|라떼|기프티콘|기프트카드|상품권|네이버\s*페이|네페|포인트|쿠폰|금액권|교환권|"
    r"이용권|관람권|예매권|초대권|티켓|치킨|케이크|피자|버거|아이스크림|스타벅스|메가커피|메가MGC|"
    r"투썸|올리브영|배달의민족|배민|편의점|캐시|마일리지|굿즈|기념품|상금|지원금|적립|"
    r"마우스|키보드|스피커|이어폰|헤드폰|스마트워치|텀블러|우산|안마의자|자동차|아이패드|갤럭시|"
    r"에어팟|에어랩|청소기|달력|캘린더|도서|반지|목걸이|팔찌|향수|화장품|식품|과자|음료수|가방|백팩|"
    r"패딩|니트|자켓|신발|괄사|마사지기|로션|앰플|젤리|생리대|휴지|키친타월|수세미|양말|수건|타월|"
    r"캔들|포토카드|사인볼|숙박|호텔|리조트|선물하기|기프트|만원|천원|원권|원\s*상당")
_SURVEY_POLICY_RE = re.compile(
    r"설문|조사|의견|수렴|만족도|평가|심사|투표|선정|정책|공청|접수|개선|방안|어떻게|무엇|"
    r"알려주세요|골라주세요|들려주세요|좋을까요|참여하세요|생각|어디에서|어디서|접하고|듣는다|"
    r"수립|만들기|활성화|규제|불편")
_NOISE_MARKETING_RE = re.compile(
    r"마케팅\s*수신|수신\s*동의|수신동의|회원\s*가입|회원가입|신규\s*가입|신규가입|가입\s*하고|가입\s*이벤트")
_BROKEN_AGENCY_RE = re.compile(
    r"신규\s*친구추가|친구\s*추가|카톡\s*친구|매일\s*\d+\s*시|^사전\s*신청$|^예고|만족도$|년도$|"
    r"^리마$|^경기도\s*자원$|^성평등가족부")
_BROKEN_TITLE_RE = re.compile(
    r"^\[(?:사전\s*신청|리마|경기도\s*자원|예고[^\]]{0,20}|[^\]]{0,20}만족도|[^\]]{0,20}년도|"
    r"매일\s*\d+\s*시)\]|^(?:st\s*)?신규\s*친구추가시|카톡\s*친구\s*추가\s*이벤트")
_JUNK_PRIZE_RE = re.compile(r"유료상품\s*이용현황|^이용현황$|^이용\s*현황")
_NEWS_COMMUNITY_HOSTS = ("news.hada.io", "hada.io", "news.google.com")
_SURVEY_PORTAL_HOSTS = ("epeople.go.kr", "modu.go.kr", "mvoting.seoul.go.kr")


def _host_of(url) -> str:
    try:
        return (urlparse(str(url or "")).netloc or "").lower().removeprefix("www.")
    except Exception:
        return ""


def agency_looks_broken(agency, title="") -> bool:
    """기관명 자리에 제목 앞부분/일반 서술어가 깨져 들어간 경우."""
    a = str(agency or "").strip()
    t = str(title or "").strip()
    if a and _BROKEN_AGENCY_RE.search(a):
        return True
    if t and _BROKEN_TITLE_RE.search(t):
        return True
    return False


def clean_agency(agency, title="") -> str:
    """깨진 기관명은 기관 필드에서 비운다(추정 기관명을 지어내지 않음)."""
    a = clean(agency)
    if a and agency_looks_broken(a, title):
        return ""
    return a


def flags_set(flags) -> set[str]:
    """flags 를 항상 set[str] 으로 통일(JSON 문자열·리스트·쉼표 구분 모두 허용)."""
    if flags is None:
        return set()
    if isinstance(flags, str):
        s = flags.strip()
        if not s:
            return set()
        try:
            v = json.loads(s)
            if isinstance(v, list):
                return {str(x) for x in v}
        except Exception:
            pass
        return {x.strip() for x in s.split(",") if x.strip()}
    if isinstance(flags, (list, tuple, set, frozenset)):
        return {str(x) for x in flags}
    return {str(flags)}


def noise_reason(agency, title, prize, deadline="", method="", url="", flags=None) -> str | None:
    """공개 이벤트가 아닌 노이즈 사유 코드(없으면 None).

    - junk_prize            : 경품 필드가 '유료상품 이용현황' 같은 파싱 오탐
    - news_community        : GeekNews/Show GN, 구글뉴스 RSS 같은 뉴스·커뮤니티 글
    - no_prize_survey       : 경품 미표기 + 보상 신호 0 + 정책/민원/행정 설문·의견수렴·보도기사
    - nodeadline_fee        : 마감 미표기 + 유료 플래그
    - nodeadline_signup     : 마감 미표기 + 마케팅 수신동의/회원가입
    - nodeadline_broken_agency : 마감 미표기 + 기관명 깨짐
    """
    a = str(agency or "").strip()
    t = str(title or "").strip()
    p = str(prize or "").strip()
    m = str(method or "")
    u = str(url or "")
    h = _host_of(u)
    if not t:
        return None
    if _JUNK_PRIZE_RE.search(p):
        return "junk_prize"
    if h in _NEWS_COMMUNITY_HOSTS or re.match(r"^Show\s+(?:GN|HN)\b", t):
        return "news_community"
    if _PLACEHOLDER_PRIZE_RE.match(p) and not _REWARD_SIGNAL_RE.search(t + " " + m):
        survey_like = (bool(_SURVEY_POLICY_RE.search(t + " " + m))
                       or h in _SURVEY_PORTAL_HOSTS
                       or "portal" in m.lower()
                       or bool(re.search(r"(?:^|\|)\s*article\s*(?:\||$)", m)))
        if survey_like:
            return "no_prize_survey"
    if not str(deadline or "").strip():
        fl = flags_set(flags)
        if "fee" in fl:
            return "nodeadline_fee"
        if _NOISE_MARKETING_RE.search(t):
            return "nodeadline_signup"
        if agency_looks_broken(a, t):
            return "nodeadline_broken_agency"
    return None


# ──────────────────────────────────────────────────────────────
# 유튜브 소규모 채널 이벤트 필터 (2026-12-29)
#   제목에 이벤트·나눔·추첨·선물·기프티콘·경품·댓글 류가 있고,
#   공고·건설·경기·정부 같은 무관 키워드가 없을 때만 유튜브 이벤트로 본다.
#   (유튜브 수집 후보 생성 단계에서만 쓴다 — 기존 대장 시드 행 필터에는 쓰지 않는다)
# ──────────────────────────────────────────────────────────────
YT_EVENT_RE = re.compile(
    r"이벤트|나눔|추첨|선물|경품|기프티콘|기프트\s*카드|상품권|증정|"
    r"(?<!부탁)(?<!감사)(?<!말씀)(?<!양해)(?<!소개)(?<!전해)(?<!전해 )(?<!안내)(?<!안내 )"
    r"(?<!추천)(?<!설명)(?<!설명 )(?<!알려)(?<!문의)(?<!요청)(?<!신청)(?<!사과)드립니다|"
    r"구독자\s*(?:이벤트|감사|기념|특별|한정|전용|100|1,?000|천|만|돌파|달성|모집|나눔|추첨|선물)|"
    r"팔로워\s*(?:이벤트|기념|감사|돌파|달성|100|천|만)|"
    r"댓글|giveaway|래플|raffle", re.I)
# 제목에는 이벤트 키워드가 없지만 설명·본문 앞부분에 '명확한 이벤트 문구'가 있는 경우만 통과
YT_DESC_EVENT_RE = re.compile(
    r"(?:댓글|구독자|팔로워|나눔|추첨|경품|이벤트)\s*(?:이벤트|참여|추첨|안내|진행)|"
    r"이벤트\s*(?:안내|기간|참여|진행|공지)|경품\s*(?:증정|추첨|으로|지급)|"
    r"(?:증정|드림|드립니다|나눔)\s*(?:이벤트|합니다|해요|해드려요|해드립니다)", re.I)
# 당첨자 '결과 발표 완료'만 제외한다 — '당첨자 발표: 1/2', '당첨 인원: 10명', '추첨을 통해' 같은
# 진행 중 안내 문구는 응모 가능한 이벤트이므로 통과시킨다. (YT_NOISE_RE · YT_WINNER_RE 공용)
YT_WINNER_RESULT_PAT = (
    r"당첨되신\s*(?:분|분들)|당첨을?\s*축하|축하드립니다|축하합니다|"
    r"결과\s*발표|추첨\s*결과|당첨\s*(?:결과|자\s*명단)|미당첨|재추첨|발표하|"
    r"명단\s*(?:공개|발표)|당첨자\s*명단|"
    # '당첨자 발표' 뒤에 미래 발표 예정 근거(발표일·발표: 1/2·발표 예정·발표 다음 주)가 있을 때만 응모 안내로 본다.
    # '발표 안내·알림·공지'만 붙은 문구는 예외로 보지 않는다 — 이미 발표된 당첨 결과 안내(고정 댓글 확인 등)일 수 있다.
    r"당첨자\s*(?:발표|공개)(?!"
    r"\s*(?:(?:일|날짜)(?:일|시|시간)?|예정|"
    r"[:：]?\s*(?:\d|월|다음|이후|후|예)|"
    r"(?:안내|알림|공지)\s*[:：]?\s*(?:\d|월|다음|예정|이후|후)))"
)
YT_NOISE_RE = re.compile(
    r"공고|입찰|채용|시공\s*(?:사례|현장|업체)|건설|"
    r"경기\s*(?:결과|종합|일정|하이라이트|프리뷰|장)|축구|야구|농구|배구|골프|"
    r"정부\s*(?:정책|지원|공고|발표)|정책\s*(?:발표|설명회|토론)|법안|국회|선거|"
    r"재난|태풍|날씨|주가|증시|코인\s*(?:시세|전망|급등|폭락)|환율|로또|운세|"
    r"발표회|컨퍼런스|박람회|전시회|학회|세미나|웨비나|설명회|언팩|"
    r"공모전|경진대회|자격증|인강|특강|보도\s*기사|뉴스|"
    # 당첨자 발표 완료·결과 공개 영상/게시물은 응모할 수 있는 이벤트가 아니므로 제외
    # ('당첨자 발표: 1/2'·'당첨 인원: 10명'·'추첨을 통해' 같은 진행 안내는 통과)
    + YT_WINNER_RESULT_PAT + r"|"
    # 댓글 참여 유도만 하는 일반 영상/게시물(“댓글로 남겨주세요” 류) 제외
    r"댓글로\s*(?:남겨|알려|적어|자유|의견|간단히)|댓글에도|댓글\s*\d+\s*개|"
    r"나눔\s*완료|이벤트\s*종료된|마감\s*완료", re.I)
# 판매·할인 프로모션은 '나눔·추첨' 같은 증정 신호가 함께 있을 때만 이벤트로 본다
YT_PROMO_RE = re.compile(r"할인|프로모션|보상\s*판매|특가|세일|쿠폰\s*팩|페이백|캐시백", re.I)
YT_GIVEAWAY_RE = re.compile(
    r"나눔|추첨|경품|기프티콘|상품권|증정|선물|드립니다|드림|래플|giveaway|댓글|구독자|팔로워", re.I)


YT_WINNER_RE = re.compile(YT_WINNER_RESULT_PAT, re.I)
# 언론사·뉴스 채널은 '무료 나눔' 사건보도 같은 기사가 섞여 들어오므로 키워드 검색 결과에서 채널명으로 제외
YT_NEWS_CHANNEL_RE = re.compile(r"뉴스|News|신문|일보|사건반장|연합뉴스|JTBC|MBN|TV조선|채널A|SBS|KBS|MBC|YTN", re.I)


def youtube_event_reason(title: str) -> str | None:
    """유튜브 영상·게시물 제목이 이벤트 후보인지 판정. 통과면 None."""
    t = str(title or "").strip()
    if not t:
        return "yt_empty"
    if YT_NOISE_RE.search(t):
        return "yt_offtopic"
    if YT_PROMO_RE.search(t) and not YT_GIVEAWAY_RE.search(t):
        return "yt_promo"
    if not YT_EVENT_RE.search(t):
        return "yt_not_event"
    return None


def youtube_desc_event(text: str) -> bool:
    """제목에 이벤트 키워드가 없을 때 설명·본문 앞부분에서 강한 이벤트 문구를 확인."""
    t = str(text or "").strip()
    if not t:
        return False
    if YT_NOISE_RE.search(t[:200]):
        return False
    return bool(YT_DESC_EVENT_RE.search(t[:400]))


# ──────────────────────────────────────────────────────────────
# 유튜브 숨은 이벤트 3단 스캔 (2026-12-30)
#   1단 제목(기존 youtube_event_reason) → 2단 설명란(RSS 동봉 · 추가 요청 0)
#   → 3단 고정댓글·한국어 자동자막(최근 7일 영상만 · 영상당 최대 3요청).
#   제목에 이벤트가 없어도 설명란·고정댓글·자막에 '진짜 이벤트 문구'가 있으면 후보로 올린다.
#   오탐 차단(당첨자 발표·결과 공개·할인 특가 단독·공고/뉴스)은 제목 필터와 동일하게 적용한다.
# ──────────────────────────────────────────────────────────────
YT_HIDDEN_EVENT_RE = re.compile(
    r"이벤트\s*(?:안내|기간|참여|진행|공지|응모|를\s*진행|가\s*진행)|"
    r"(?:나눔|추첨|경품|기프티콘|기프트\s*카드|상품권|선물|증정|이벤트)"
    r"\s*(?:이벤트|참여|추첨|증정|안내|진행|응모|나눔|드립니다|드려요)|"
    r"댓글\s*(?:이벤트|참여|추첨|응모)|"
    r"구독자\s*(?:이벤트|나눔|추첨|선물|혜택|특별|감사|기념|100|1,?000|천|만|돌파|달성)|"
    r"팔로워\s*(?:이벤트|기념|감사|돌파|달성|추첨|선물)|"
    r"(?:경품|상품|선물|기프티콘|상품권)\s*(?:을|를)?\s*(?:증정|추첨|지급|으로|나눔|드립니다|드려요)|"
    r"(?:증정|드림|나눔)\s*(?:이벤트|합니다|해요|해드려요|해드립니다)|"
    r"응모\s*(?:방법|기간|하기|하세요|해주세요|해\s*주세요|를\s*위해)|"
    r"추첨\s*(?:을|으로)?\s*(?:통해|진행|하여)|"
    r"giveaway|래플|raffle", re.I)


# 숨은 이벤트 문구 옆 줄에 붙은 '종료·마감 완료' 안내 — 이미 끝난 이벤트는 후보로 올리지 않는다
YT_HIDDEN_CLOSED_RE = re.compile(
    r"마감\s*완료|나눔\s*완료|이벤트\s*종료된|종료된\s*이벤트|"
    # '이벤트 종료: 12/31'·'이벤트 종료일: 12/31' 같은 마감 표기는 종료 안내가 아니다
    r"이벤트\s*종료(?!\s*(?:일|날짜|예정|[:：]?\s*(?:\d|월|다음|이후|후|예)))|"
    r"마감된\s*이벤트|이미\s*종료|종료\s*되었", re.I)


def youtube_hidden_event_match(title: str, text: str, max_len: int = 2000) -> str | None:
    """제목에 이벤트 키워드가 없는 영상의 설명란·고정댓글·자막에서 이벤트 문구를 찾는다.

    통과하면 매칭 조각(≤300자)을, 아니면 None 을 반환한다.
      · 당첨자 발표·결과 공개(YT_WINNER_RE), 무관 키워드(YT_NOISE_RE),
        할인·특가 단독 프로모션(YT_PROMO_RE & !YT_GIVEAWAY_RE)은 이벤트로 보지 않는다(제목 필터와 동일).
      · 줄 단위(설명란·고정댓글)로 먼저 보고, 줄바꿈이 없으면(자막) 매칭 지점 앞뒤 창을 쓴다.
    """
    t = str(text or "").replace("\r", "\n").strip()
    if not t:
        return None
    tt = str(title or "")
    if YT_WINNER_RE.search(tt) or YT_NOISE_RE.search(tt):
        return None
    body = t[:max_len]
    # 문서 첫머리에 이미 발표된 결과 안내가 있으면 오탐으로 본다
    if YT_WINNER_RE.search(body[:600]):
        return None
    lines = [clean(ln) for ln in body.split("\n")]
    lines = [ln for ln in lines if ln]
    if len(lines) > 1:
        # 줄 단위(설명란·고정댓글): 매칭된 줄과 뒤 2줄까지를 조각으로
        had_line_match = False
        for i, ln in enumerate(lines):
            if not YT_HIDDEN_EVENT_RE.search(ln):
                continue
            had_line_match = True
            if YT_NOISE_RE.search(ln) or YT_WINNER_RE.search(ln):
                continue
            if YT_PROMO_RE.search(tt + " " + ln) and not YT_GIVEAWAY_RE.search(ln):
                continue
            blk = " ".join(lines[i:i + 3])[:300]
            # 매칭 줄에 이어 붙는 아래 줄들까지 '종료·마감 완료·당첨 발표' 안내면 제외
            if YT_HIDDEN_CLOSED_RE.search(blk) or YT_WINNER_RE.search(blk):
                continue
            return blk.strip() or None
        if had_line_match:
            return None
        flat = " ".join(lines)
    else:
        # 한 줄로 합쳐진 텍스트(자동자막): 줄 전체가 아니라 매칭 지점 앞뒤 창(window)으로 판정한다.
        # (앞쪽의 무관한 '댓글로 남겨주세요' 같은 문구가 뒤쪽의 진짜 이벤트를 가리거나,
        #  조각이 자막 첫 300자로 잘리지 않게)
        flat = lines[0] if lines else ""
    for m in list(YT_HIDDEN_EVENT_RE.finditer(flat))[:8]:
        seg = flat[max(0, m.start() - 60): m.end() + 80]
        if YT_NOISE_RE.search(seg) or YT_WINNER_RE.search(seg) or YT_HIDDEN_CLOSED_RE.search(seg):
            continue
        if YT_PROMO_RE.search(tt + " " + seg) and not YT_GIVEAWAY_RE.search(seg):
            continue
        return seg[:300].strip() or None
    return None


def youtube_hidden_event_reason(title: str, text: str) -> str | None:
    """youtube_hidden_event_match 의 판정 사유 버전(테스트·디버그용). 통과면 None."""
    t = str(text or "").strip()
    if not t:
        return "yt_hidden_empty"
    if YT_WINNER_RE.search(str(title or "")) or YT_NOISE_RE.search(str(title or "")):
        return "yt_offtopic"
    if youtube_hidden_event_match(title, text):
        return None
    body = t[:2000]
    if YT_WINNER_RE.search(body[:600]):
        return "yt_hidden_winner"
    if YT_PROMO_RE.search(str(title or "") + " " + body) and not YT_GIVEAWAY_RE.search(body):
        return "yt_promo"
    return "yt_not_event"


# ──────────────────────────────────────────────────────────────
# 정확도 자동 정화 규칙 (2026-12-29 Phase 2)
# ──────────────────────────────────────────────────────────────
_YEAR_RE = re.compile(r"(?<!\d)(20[0-9]{2})(?!\d)")


_YEAR_BRAND_RE = re.compile(r"(?:SINCE|since|설립|창립|출시|개업|오픈)\s*20\d{2}")


def past_year_reason(title, today: datetime.date | None = None) -> str | None:
    """제목에 연도가 있는데 모두 '올해 이전'이면 작년/재작년 게시물로 보고 차단(과거 연도 게시물).
    브랜드 문구(SINCE 2008 등)는 연도 참조로 보지 않는다."""
    t = _YEAR_BRAND_RE.sub(" ", str(title or ""))
    yrs = [int(y) for y in _YEAR_RE.findall(t)]
    if not yrs:
        return None
    today = today or today_kst()
    if max(yrs) < today.year:
        return "past_year"
    return None


def sanitize_deadline(deadline: str, today: datetime.date | None = None) -> str:
    """마감일이 1년 넘게 미래(파싱 오류로 연도가 튄 값)면 버린다."""
    d = to_date(deadline)
    if not d:
        return ""
    today = today or today_kst()
    if d.year > today.year + 1:
        return ""
    return deadline


def sanitize_winner_count(wc):
    """인원수로 볼 수 없는 값(0 이하·10만 초과)은 미상으로 돌린다."""
    try:
        if wc is None:
            return None
        wc = int(wc)
    except Exception:
        return None
    return wc if 1 <= wc <= 100000 else None
