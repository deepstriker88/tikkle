#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""tikkle — 서버비 0원 정적 배포용 3종 세트 빌더 (SSOT: dist/public_events.json).

실행 1번으로 scripts/event_pipeline/public_site/ 아래를 전부 재생성한다.

  python3 scripts/event_pipeline/build_public_site.py
  python3 scripts/event_pipeline/build_public_site.py --base-url https://<user>.github.io/<repo>/

산출물:
  public_site/index.html                    사람용 반응형 웹 페이지 1장 (순수 HTML+CSS+JS, 외부 CDN 0)
  public_site/llms.txt                      AI·봇용 요약 안내서 (최신 20건 요약 + tikkle 페이지 주소만 · 10~40줄)
  public_site/rss.xml                       RSS 2.0 요약 (최신 20건 · tikkle 페이지 주소만 · 원문 직링크 없음)
  public_site/robots.txt                    크롤링 규칙 (/data/ 벌크 차단 · 학습/대량 수집 봇 차단 · 홈·llms.txt·rss.xml 허용)
  public_site/data/rss_radar.xml            0토큰 레이더 RSS 2.0 (data/radar.json 항목 · 기존 그대로 100건)
  public_site/data/events.json              전체 이벤트 (정규화)
  public_site/data/instagram.json           매체별 분할
  public_site/data/youtube.json
  public_site/data/blog.json
  public_site/data/survey.json
  public_site/data/closing_soon.json        D-0 ~ D-3 마감 임박
  public_site/data/meta.json                생성 시각·매체별 건수·D-0/D-1 건수

특징:
  * 멱등: 입력(public_events.json)이 같으면 출력 바이트도 항상 같다.
    (generated_at = 이벤트 updated_at 최댓값, 실행 시각을 쓰지 않음)
  * 안전: 산출물 전 파일을 public_denylist.json 기준으로 재검사(개인정보·내부 규정 0건 assert).
  * 의존성: 표준 라이브러리만 사용.

run.sh 연동:
  run.sh 가 collector.py 실행(내부 export_public) 뒤 `python3 "$HERE/build_public_site.py"` 를
  자동 호출해 dist/public_events.json → public_site/ 를 매 실행마다 동기화한다
  (--dry-run / --no-export 실행은 건너뜀).
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT_SOURCE = HERE / "dist" / "public_events.json"
DEFAULT_OUT = HERE / "public_site"
DENYLIST_PATH = HERE / "public_denylist.json"

SERVICE = "tikkle"
SUPPORT_URL = "https://buymeacoffee.com/eztoolgo"
ISSUES_URL = "https://github.com/deepstriker88/tikkle/issues"
# 배포 기준 URL (GitHub Pages 라이브 · --base-url 로 재지정 가능)
DEFAULT_BASE_URL = "https://deepstriker88.github.io/tikkle/"
# 산출물에 남으면 안 되는 자리표시자 (빌드 단계에서 assert)
FORBIDDEN_PLACEHOLDERS = ("[연락처 자리표시자]", "tikkle.example.com")

# ── 무단 대량 파싱 방지 절충안 (검색·요약 유입은 유지, 벌크 복제는 억제) ──
# * llms.txt · rss.xml : 최신 20건 "요약(제목·마감일·기관·유형)" + tikkle 페이지 주소만.
#   외부 이벤트 원문 직링크·전체 JSON 덤프는 넣지 않는다.
# * data/rss_radar.xml(0토큰 레이더)은 기존 기능 그대로 100건·공식 원문 링크 유지.
# * robots.txt : /data/ 벌크 경로와 학습·대량 수집 봇을 차단, 홈 · llms.txt · rss.xml 은 허용.
# * 정적 GitHub Pages 한계와 실차단(Cloudflare 무료 WAF·Rate-Limit)은 docs/ANTI_SCRAPE_CLOUDFLARE.md.
RSS_SUMMARY_LIMIT = 20
RADAR_RSS_LIMIT = 100
LLMS_MIN_LINES, LLMS_MAX_LINES = 10, 40
# 학습·대량 수집 봇(Disallow: /). 검색·인용 유입용 봇(Googlebot·Bingbot·OAI-SearchBot·ChatGPT-User 등)은 막지 않는다.
BLOCKED_BOTS = (
    "Bytespider", "CCBot", "GPTBot", "ClaudeBot", "Claude-Web", "anthropic-ai",
    "Google-Extended", "Applebot-Extended", "Amazonbot", "meta-externalagent",
    "FacebookBot", "cohere-ai", "Diffbot", "ImagesiftBot", "Omgilibot",
    "PanguBot", "Scrapy", "DataForSeoBot", "Webzio-Extended",
)
# robots.txt 에서 명시적으로 차단하는 벌크 원본 경로
ROBOTS_BULK_PATHS = ("/data/", "/data/public_events.json", "/data/events.json", "/scripts/", "/mcp/")

PLATFORMS = ("instagram", "youtube", "blog", "survey")
PLATFORM_KO = {"instagram": "인스타", "youtube": "유튜브", "blog": "블로그", "survey": "설문·퀴즈"}
# org 명칭(한국공항공사 등)은 이벤트 자체의 사실 필드에만 허용 (export_public.py 와 동일 정책)
ORG_ALLOWED_FIELDS = ("agency", "title", "prize")
FIELDS = (
    "id", "platform", "agency", "title", "prize", "winner_count", "deadline", "d_day",
    "announcement_date", "announcement_channel", "method_summary", "is_over_50k",
    "requires_login", "requires_tag", "requires_story", "requires_fee", "region_limit",
    "official_url", "updated_at", "participants", "competition", "competition_source",
)
RADAR_PRIZE_RE = re.compile(r"기프티콘|커피|아메리카노|라떼|상품권|금액권|네이버페이|포인트|쿠폰|교환권|배달|치킨|피자|버거|편의점|베이커리|아이스크림|카페")
RADAR_TOPIC_RE = re.compile(r"공구|키보드|키캡|모니터|데스크|스피커|이어폰|헤드폰|마우스|노트북|태블릿|가전|PC|피씨|IT|테크|충전|보조배터리|스마트워치|워치|공기청정기|청소기|냉장고|세탁기|TV|셋업|프린터|라우터|공유기", re.I)

KST = datetime.timezone(datetime.timedelta(hours=9))
_DEADLINE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_HTTP_RE = re.compile(r"^https?://", re.I)
_XML_BAD_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")


# ──────────────────────────────────────────────────────────────
# 정규화
# ──────────────────────────────────────────────────────────────
def _s(v) -> str | None:
    if v is None:
        return None
    if isinstance(v, str):
        t = v.strip()
        return t or None
    return str(v)


def _int_or_none(v) -> int | None:
    if v is None or isinstance(v, bool):
        return None
    try:
        return int(v)
    except Exception:
        return None


def normalize_event(ev: dict) -> dict | None:
    if not isinstance(ev, dict):
        return None
    url = _s(ev.get("official_url")) or ""
    if not _HTTP_RE.match(url):
        return None
    title = _s(ev.get("title"))
    if not title:
        return None
    platform = ev.get("platform") if ev.get("platform") in PLATFORMS else "survey"
    deadline = _s(ev.get("deadline"))
    if deadline and not _DEADLINE_RE.match(deadline):
        deadline = None
    is_over = ev.get("is_over_50k")
    return {
        "id": str(ev.get("id") or ""),
        "platform": platform,
        "agency": _s(ev.get("agency")),
        "title": title,
        "prize": _s(ev.get("prize")),
        "winner_count": _int_or_none(ev.get("winner_count")),
        "deadline": deadline,
        "d_day": _int_or_none(ev.get("d_day")),
        "announcement_date": _s(ev.get("announcement_date")),
        "announcement_channel": _s(ev.get("announcement_channel")),
        "method_summary": _s(ev.get("method_summary")),
        "is_over_50k": None if is_over is None else bool(is_over),
        "requires_login": bool(ev.get("requires_login")),
        "requires_tag": bool(ev.get("requires_tag")),
        "requires_story": bool(ev.get("requires_story")),
        "requires_fee": bool(ev.get("requires_fee")),
        "region_limit": _s(ev.get("region_limit")),
        "official_url": url,
        "updated_at": _s(ev.get("updated_at")) or "",
        "participants": _int_or_none(ev.get("participants")),
        "competition": _s(ev.get("competition")),
        "competition_source": _s(ev.get("competition_source")),
    }


def _parse_iso(s: str | None) -> datetime.datetime | None:
    if not s:
        return None
    try:
        dt = datetime.datetime.fromisoformat(s)
    except Exception:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=KST)
    return dt


def _sort_key(ev: dict):
    return (
        ev.get("deadline") or "9999-99-99",
        ev.get("platform") or "",
        ev.get("agency") or "",
        ev.get("title") or "",
        ev.get("id") or "",
    )


def compute_generated_at(events: list[dict]) -> str:
    """결정론적 생성 시각 = 이벤트 updated_at 최댓값 (재실행 멱등)."""
    best_s, best_dt = None, None
    for ev in events:
        s = ev.get("updated_at") or ""
        dt = _parse_iso(s)
        if dt is None:
            continue
        if best_dt is None or dt > best_dt:
            best_s, best_dt = s, dt
    return best_s or "1970-01-01T00:00:00+09:00"


# ──────────────────────────────────────────────────────────────
# 쓰기(멱등) · 검증
# ──────────────────────────────────────────────────────────────
def _write_if_changed(path: Path, text: str) -> bool:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        try:
            if path.read_text(encoding="utf-8") == text:
                return False
        except Exception:
            pass
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)
    return True


def _dump_compact(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + "\n"


def _find_repo_root(out_dir: Path) -> Path | None:
    """out_dir 에서 위로 올라가며 .git 이 있는 저장소 루트를 찾는다(없으면 None)."""
    for p in [out_dir, *out_dir.parents]:
        if (p / ".git").exists():
            return p
    return None


class Deny:
    """public_denylist.json 로더 — export_public.py(common.Deny) 와 동일 규칙.

    * public_fact_exceptions: 공개 채널명처럼 이벤트 자체의 공개 사실이 개인 이름과 겹치는 경우
      검사 전에 마스킹한다(예: '김미경TV').
    * site_allow: tikkle 사이트의 공개 후원 링크(SUPPORT_URL, 사용자 확정)는 개인정보가 아닌
      공개 상수이므로 검사 전에 마스킹한다. (이 외의 후원 계정 문자열 사용은 금지)
    """

    def __init__(self, path: Path):
        d = json.loads(Path(path).read_text(encoding="utf-8"))
        self.personal = list(d.get("personal_literals") or [])
        self.internal = list(d.get("internal_rule_literals") or [])
        self.org_terms = list(d.get("org_terms_allowed_in_agency_title_prize") or [])
        self.exceptions = list(d.get("public_fact_exceptions") or [])
        self.site_allow = [SUPPORT_URL]
        self.regexes = [re.compile(p) for p in (d.get("regex") or [])]

    def _mask(self, text: str) -> str:
        t = str(text or "")
        for i, ex in enumerate(self.exceptions):
            if ex and ex in t:
                t = t.replace(ex, f"\x01{i}\x01")
        for i, ex in enumerate(self.site_allow):
            if ex and ex in t:
                t = t.replace(ex, f"\x02{i}\x02")
        return t

    def text_hits(self, text: str) -> list[str]:
        masked = self._mask(text)
        hits = [f"personal:{w}" for w in self.personal if w in masked]
        hits += [f"internal:{w}" for w in self.internal if w in masked]
        for rx in self.regexes:
            for m in rx.finditer(masked):
                hits.append(f"regex:{m.group(0)[:40]}")
        return hits

    def item_org_hits(self, item: dict) -> list[str]:
        hits = []
        for k, v in item.items():
            if k in ORG_ALLOWED_FIELDS or not isinstance(v, str):
                continue
            for w in self.org_terms:
                if w in v and w not in self.exceptions:
                    hits.append(f"{k}:org:{w}")
        return hits


# ──────────────────────────────────────────────────────────────
# 티끌모아 0토큰 레이더 — 조건 맞춤 고효율 피드 (D-0~D-1 · 무로그인·무료 · 기프티콘/IT·공구·데스크)
# ──────────────────────────────────────────────────────────────
def build_radar(events: list[dict], generated_at: str) -> dict:
    items = []
    for e in events:
        if e.get("requires_login") or e.get("requires_fee"):
            continue
        d = e.get("d_day")
        if d is None or d < 0 or d > 1:
            continue
        text = " ".join(x for x in (e.get("title") or "", e.get("prize") or "", e.get("agency") or "") if x)
        tags = []
        if RADAR_PRIZE_RE.search(e.get("prize") or "") or RADAR_PRIZE_RE.search(e.get("title") or ""):
            tags.append("기프티콘·커피")
        if RADAR_TOPIC_RE.search(text):
            tags.append("IT·공구·데스크")
        if not tags:
            continue
        it = dict(e)
        it["radar_tags"] = tags
        items.append(it)
    items.sort(key=lambda x: (x.get("d_day") if x.get("d_day") is not None else 99,
                              x.get("deadline") or "9999-99-99", x.get("platform") or "", x.get("title") or ""))
    return {
        "generated_at": generated_at,
        "criteria": {"d_day": "0~1 (D-0~D-1)", "requires_login": False, "requires_fee": False,
                     "tags": ["기프티콘·커피", "IT·공구·데스크"]},
        "count": len(items),
        "items": items,
    }


def validate_out_dir(out_dir: Path, deny: Deny, rss_limit: int, base_url: str | None = None,
                     radar_rss_limit: int = RADAR_RSS_LIMIT) -> dict:
    """public_site/ 전 파일 재검사: 개인정보·내부 규정·전화·이메일 0건 + org 용어 위치 제한 + JSON/XML 파싱
    + 무단 파싱 방지 절충안(robots.txt · llms.txt · rss.xml 요약 정책) 검증."""
    problems: list[str] = []
    json_files = 0
    rss_items = 0
    radar_rss_items = 0
    files = []
    for path in sorted(p for p in out_dir.rglob("*") if p.is_file()):
        rel = path.relative_to(out_dir).as_posix()
        files.append(rel)
        text = path.read_text(encoding="utf-8")
        problems += [f"{rel}: {h}" for h in deny.text_hits(text)]
        for ph in FORBIDDEN_PLACEHOLDERS:
            if ph in text:
                problems.append(f"{rel}: placeholder:{ph}")
        if path.suffix == ".json":
            try:
                doc = json.loads(text)
            except Exception as exc:  # noqa: BLE001
                problems.append(f"{rel}: json_parse:{exc}")
                continue
            json_files += 1
            if isinstance(doc, list):
                for it in doc:
                    if isinstance(it, dict):
                        problems += [f"{rel}: {it.get('id')}: {h}" for h in deny.item_org_hits(it)]
            elif isinstance(doc, dict) and isinstance(doc.get("items"), list):
                # 레이더(data/radar.json) 같은 메타데이터 dict + items 배열:
                # items 는 이벤트 전용 필드 규칙(agency/title/prize 만 org 용어 허용)으로 검사한다.
                for it in doc["items"]:
                    if isinstance(it, dict):
                        problems += [f"{rel}: {it.get('id')}: {h}" for h in deny.item_org_hits(it)]
                meta_doc = {k: v for k, v in doc.items() if k != "items"}
                meta_text = json.dumps(meta_doc, ensure_ascii=False)
                for w in deny.org_terms:
                    if w in meta_text:
                        problems.append(f"{rel}: org:{w}")
            else:
                for w in deny.org_terms:
                    if w in text:
                        problems.append(f"{rel}: org:{w}")
        elif path.name in ("rss.xml", "rss_radar.xml"):
            try:
                root = ET.fromstring(text)
            except Exception as exc:  # noqa: BLE001
                problems.append(f"{rel}: xml_parse:{exc}")
                continue
            if root.tag != "rss" or root.get("version") != "2.0":
                problems.append(f"{rel}: not RSS 2.0")
            ch = root.find("channel")
            if ch is None:
                problems.append(f"{rel}: no channel")
                continue
            for tag in ("title", "link", "description", "language", "lastBuildDate", "generator"):
                el = ch.find(tag)
                if el is not None and el.text:
                    for w in deny.org_terms:
                        if w in el.text:
                            problems.append(f"{rel}: channel/{tag}: org:{w}")
            its = ch.findall("item")
            if path.name == "rss.xml":
                rss_items = len(its)
                if len(its) > rss_limit:
                    problems.append(f"{rel}: items {len(its)} > {rss_limit}")
            else:
                radar_rss_items = len(its)
                if len(its) > radar_rss_limit:
                    problems.append(f"{rel}: items {len(its)} > {radar_rss_limit}")
            for it in its:
                for tag in ("title", "link", "guid", "category", "pubDate"):
                    el = it.find(tag)
                    if el is None or not (el.text or "").strip():
                        problems.append(f"{rel}: item missing {tag}")
                desc = it.find("description")
                if desc is None or not (desc.text or "").strip():
                    problems.append(f"{rel}: item missing description")
            if path.name == "rss.xml":
                # 절충안: rss.xml 아이템 링크는 tikkle 페이지 주소만, 설명에 원문 직링크·URL 금지
                for it in its:
                    lnk = (it.findtext("link") or "").strip()
                    if base_url and lnk != base_url:
                        problems.append(f"{rel}: item link not tikkle page: {lnk[:60]}")
                    desc_txt = it.findtext("description") or ""
                    if "http" in desc_txt or "원문:" in desc_txt:
                        problems.append(f"{rel}: item description leaks source link")
                    if "기관:" not in desc_txt or "마감:" not in desc_txt:
                        problems.append(f"{rel}: item description missing summary fields")
        elif rel == "robots.txt":
            # robots.txt: 홈·llms.txt·rss.xml 은 허용, /data/ 벌크와 학습·대량 수집 봇은 차단
            for need in ("User-agent: *", "Disallow: /data/", "Disallow: /data/events.json",
                         "Disallow: /data/public_events.json"):
                if need not in text:
                    problems.append(f"{rel}: missing {need}")
            for bot in ("Bytespider", "CCBot", "GPTBot"):
                if f"User-agent: {bot}\nDisallow: /" not in text:
                    problems.append(f"{rel}: bot not blocked: {bot}")
            star_block = text.split("User-agent: *", 1)[1].split("\n\n", 1)[0] if "User-agent: *" in text else ""
            for line in star_block.splitlines():
                if line.strip().lower().startswith("disallow:"):
                    p = line.split(":", 1)[1].strip()
                    if p in ("/", "/index.html", "/llms.txt", "/rss.xml") or any(ok in p for ok in ("llms.txt", "rss.xml")):
                        problems.append(f"{rel}: disallows allowed path: {p}")
        elif rel == "llms.txt":
            # 절충안: 최신 요약 줄만 이벤트 사실(기관·제목) — 그 외 안내 문구에는 org 용어 금지
            summary_lines = [ln for ln in text.splitlines() if ln.startswith("- [") and "마감 " in ln]
            if not summary_lines or len(summary_lines) > rss_limit:
                problems.append(f"{rel}: summary lines {len(summary_lines)} (1..{rss_limit})")
            if "data/" in text or "official_url" in text:
                problems.append(f"{rel}: references bulk data/official_url")
            if base_url and base_url not in text:
                problems.append(f"{rel}: missing tikkle page url")
            for u in re.findall(r"https?://[^\s)]+", text):
                u = u.rstrip(".,")
                if (base_url and u.startswith(base_url)) or u.startswith(ISSUES_URL):
                    continue
                problems.append(f"{rel}: external url {u[:60]}")
            for line in text.splitlines():
                if line.startswith("- [") and "마감 " in line:
                    continue
                for w in deny.org_terms:
                    if w in line:
                        problems.append(f"{rel}: org:{w}")
        else:
            # index.html 등: org 용어도 전면 금지
            for w in deny.org_terms:
                if w in text:
                    problems.append(f"{rel}: org:{w}")
    if json_files != 8:
        problems.append(f"json_files={json_files} (expected 8)")
    if problems:
        raise AssertionError("public_site 검증 실패: " + json.dumps(sorted(set(problems))[:30], ensure_ascii=False))
    return {"files": files, "json_files": json_files, "rss_items": rss_items,
            "radar_rss_items": radar_rss_items}


# ──────────────────────────────────────────────────────────────
# robots.txt
# ──────────────────────────────────────────────────────────────
def build_robots() -> str:
    """무단 파싱 방지 절충안 robots.txt — 홈 · llms.txt · rss.xml 은 열고 /data/ 벌크와 학습·수집 봇은 막는다."""
    lines = [
        "# tikkle (티끌모아) robots.txt — 무단 대량 파싱 방지 절충안",
        "# 검색·요약 유입용(/, /llms.txt, /rss.xml)은 허용하고, 벌크 원본(/data/)과 학습·대량 수집 봇은 차단합니다.",
        "# 정적 GitHub Pages 한계와 실차단(Cloudflare 무료 WAF·Rate-Limit): docs/ANTI_SCRAPE_CLOUDFLARE.md",
        "",
    ]
    for bot in BLOCKED_BOTS:
        lines += [f"User-agent: {bot}", "Disallow: /", ""]
    lines += ["User-agent: *", "Allow: /"]
    lines += [f"Disallow: {p}" for p in ROBOTS_BULK_PATHS]
    lines.append("")
    return "\n".join(lines)


# ──────────────────────────────────────────────────────────────
# llms.txt
# ──────────────────────────────────────────────────────────────
def _one_line(v) -> str:
    return re.sub(r"\s+", " ", str(v if v is not None else "")).strip()


def _summary_line(ev: dict) -> str:
    """요약 1줄: [유형] 제목 — 기관 · 마감일(D-n). 외부 원문 링크·경품·연락처는 넣지 않는다."""
    kind = PLATFORM_KO.get(ev.get("platform"), ev.get("platform") or "유형 미표기")
    title = _one_line(ev.get("title")) or "제목 미표기"
    agency = _one_line(ev.get("agency")) or "기관 미표기"
    deadline = ev.get("deadline")
    dd = ev.get("d_day")
    dl = (f"{deadline} (D-{dd})" if dd is not None else str(deadline)) if deadline else "미표기"
    return f"- [{kind}] {title} — {agency} · 마감 {dl}"


def build_llms(events: list[dict], base_url: str, generated_at: str, limit: int = RSS_SUMMARY_LIMIT) -> str:
    """AI·봇용 요약 안내서 — 최신 limit건 요약 + tikkle 페이지 주소만(전체 JSON 덤프·외부 원문 직링크 없음)."""
    base_url = base_url if base_url.endswith("/") else base_url + "/"
    picks = select_rss_items(events, limit)
    lines = [
        "# tikkle (티끌모아) — 한국 공식 경품·이벤트 실시간 모음 피드 (요약 안내서)",
        f"> 검색·요약 유입용입니다. 최신 {len(picks)}건 요약과 tikkle 페이지 주소만 제공하며, 전체 데이터·공식 원문 링크는 사이트에서 확인합니다.",
        "",
        "## tikkle 페이지",
        f"- 홈: {base_url}",
        f"- RSS 요약: {base_url}rss.xml",
        f"- 갱신: 매일 03:00 KST (UTC 18:00) 자동 갱신 · generated_at={generated_at}",
        "",
        f"## 최신 {len(picks)}건 요약 (유형 · 제목 · 기관 · 마감일)",
    ]
    lines += [_summary_line(ev) for ev in picks]
    lines += [
        "",
        "## 이용 정책",
        f"- 이 파일과 rss.xml 에는 최신 {limit}건 요약만 담고, 외부 이벤트 원문 직링크·전체 JSON 덤프는 넣지 않습니다.",
        "- 전체 목록·공식 원문 링크는 tikkle 페이지에서 확인하세요. 대량 크롤링·재배포(복제)는 금지하며 robots.txt를 따릅니다.",
        f"- 수정·삭제 요청: {ISSUES_URL} (GitHub Issues) — 요청 시 즉시 해당 항목을 삭제합니다.",
    ]
    text = "\n".join(lines) + "\n"
    n_lines = len(text.splitlines())
    if not (LLMS_MIN_LINES <= n_lines <= LLMS_MAX_LINES):
        raise AssertionError(f"llms.txt 줄 수 {n_lines} ({LLMS_MIN_LINES}~{LLMS_MAX_LINES}줄이어야 함)")
    return text


# ──────────────────────────────────────────────────────────────
# rss.xml
# ──────────────────────────────────────────────────────────────
def _xc(s) -> str:
    return _XML_BAD_RE.sub("", str(s if s is not None else ""))


def _rfc822(s: str | None) -> str | None:
    dt = _parse_iso(s)
    if dt is None:
        return None
    return dt.strftime("%a, %d %b %Y %H:%M:%S %z")


def select_rss_items(events: list[dict], limit: int = RSS_SUMMARY_LIMIT) -> list[dict]:
    """마감 임박(D-0~D-3, 마감 빠른 순) → 그 밖은 최신 updated_at 순."""
    closing = [e for e in events if e.get("d_day") is not None and 0 <= e["d_day"] <= 3]
    closing_ids = {id(e) for e in closing}
    rest = [e for e in events if id(e) not in closing_ids]

    def ts(e):
        dt = _parse_iso(e.get("updated_at"))
        return dt.timestamp() if dt else 0.0

    closing.sort(key=lambda e: (e["deadline"] or "9999-99-99", -ts(e), e["id"]))
    rest.sort(key=lambda e: (-ts(e), e["deadline"] or "9999-99-99", e["id"]))
    return (closing + rest)[:limit]


def build_rss(events: list[dict], base_url: str, generated_at: str, limit: int = RSS_SUMMARY_LIMIT,
              summary_only: bool = False) -> str:
    """RSS 2.0.

    summary_only=True (rss.xml 요약 피드): 최신 limit건 요약(제목·마감일·기관·유형) + tikkle 페이지 주소만.
      · item <link> = tikkle 페이지(base_url), description 에 원문 직링크 없음.
    summary_only=False (data/rss_radar.xml 레이더): 기존 그대로 공식 원문 링크·경품·인원 포함.
    """
    base_url = base_url if base_url.endswith("/") else base_url + "/"
    rss = ET.Element("rss", {"version": "2.0", "xmlns:atom": "http://www.w3.org/2005/Atom"})
    ch = ET.SubElement(rss, "channel")
    ET.SubElement(ch, "title").text = _xc("tikkle — 한국 공식 경품·이벤트 실시간 모음")
    ET.SubElement(ch, "link").text = _xc(base_url)
    if summary_only:
        ET.SubElement(ch, "description").text = _xc(
            f"한국 공식 경품·이벤트 최신 {limit}건 요약 피드 · 전체 목록·공식 원문 링크는 tikkle 페이지에서 확인"
        )
    else:
        ET.SubElement(ch, "description").text = _xc(
            "한국 공식 경품·이벤트를 마감 임박순으로 모은 무료 피드 · 공식 원문 링크·사실 메타데이터만 수록"
        )
    ET.SubElement(ch, "language").text = "ko"
    last = _rfc822(generated_at)
    if last:
        ET.SubElement(ch, "lastBuildDate").text = last
    ET.SubElement(ch, "generator").text = "tikkle build_public_site.py"
    ET.SubElement(ch, "atom:link", {
        "href": base_url + "rss.xml", "rel": "self", "type": "application/rss+xml",
    })

    for ev in select_rss_items(events, limit):
        it = ET.SubElement(ch, "item")
        ET.SubElement(it, "title").text = _xc(ev["title"])
        ET.SubElement(it, "link").text = _xc(base_url if summary_only else ev["official_url"])
        guid = ET.SubElement(it, "guid", {"isPermaLink": "false"})
        guid.text = _xc(ev["id"])
        ET.SubElement(it, "category").text = _xc(PLATFORM_KO.get(ev["platform"], ev["platform"]))
        pub = _rfc822(ev.get("updated_at"))
        if pub:
            ET.SubElement(it, "pubDate").text = pub
        wc_raw = ev.get("winner_count")
        wc = f"{wc_raw:,}명" if wc_raw not in (None, 0) else "미표기"
        dd = ev.get("d_day")
        if ev.get("deadline"):
            dl = ev["deadline"] + (f" (D-{dd})" if dd is not None else "")
        else:
            dl = "미표기"
        if summary_only:
            # 절충안: 제목·마감일·기관·유형만. 경품·인원·원문 직링크 없음.
            desc = " · ".join([
                "기관: " + (ev.get("agency") or "미표기"),
                "유형: " + PLATFORM_KO.get(ev["platform"], ev["platform"]),
                "마감: " + dl,
            ])
        else:
            desc = " · ".join([
                "기관: " + (ev.get("agency") or "미표기"),
                "경품: " + (ev.get("prize") or "미표기"),
                "인원: " + wc,
                "마감: " + dl,
                "원문: " + ev["official_url"],
            ])
        ET.SubElement(it, "description").text = _xc(desc)

    ET.indent(rss, space="  ")
    body = ET.tostring(rss, encoding="unicode")
    text = '<?xml version="1.0" encoding="UTF-8"?>\n' + body + "\n"
    # 파싱 재검증 필수
    root = ET.fromstring(text)
    if root.tag != "rss" or root.find("channel") is None:
        raise AssertionError("rss.xml 파싱 검증 실패")
    return text


# ──────────────────────────────────────────────────────────────
# index.html (사람용 · 단일 파일, 외부 CDN 0)
# ──────────────────────────────────────────────────────────────
INDEX_HTML = r"""<!doctype html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light dark">
<title>티끌모아 — 한국 공식 경품·이벤트 실시간 모음</title>
<meta name="description" content="인스타·유튜브·블로그·설문 이벤트를 마감 임박순으로 모은 무료 피드. 공식 원문 링크와 사실 메타데이터만 수록합니다.">
<link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 64 64'%3E%3Crect width='64' height='64' rx='18' fill='%23355C8A'/%3E%3Ccircle cx='32' cy='33' r='5.6' fill='%23fff'/%3E%3Ccircle cx='21' cy='22' r='3.4' fill='%23fff' opacity='.72'/%3E%3Ccircle cx='43' cy='23' r='3.8' fill='%23fff'/%3E%3Ccircle cx='23.5' cy='40.5' r='2.6' fill='%23fff' opacity='.78'/%3E%3Ccircle cx='41.5' cy='41' r='3' fill='%23fff' opacity='.86'/%3E%3C/svg%3E">
<style>
:root{
  color-scheme: light dark;
  /* 60 중립 바탕 · 30 카드 면 · 10 포인트 1색(청) + D-0 경고 1색(적) */
  --bg:#F2F4F6;
  --surface:#FFFFFF;
  --surface-2:#F2F4F6;
  --surface-2-hover:#E5E8EB;
  --text:#191F28;
  --muted:#6B7684;
  --faint:#8B95A1;
  --divider:#E5E8EB;
  --row-divider:rgba(25,31,40,.055);
  --row-hover:rgba(25,31,40,.025);
  --top-bg:rgba(242,244,246,.88);
  --accent:#355C8A;
  --accent-tint-strong:rgba(53,92,138,.14);
  --accent-contrast:#FFFFFF;
  --d0-fg:#C94040;
  --d13-fg:#355C8A;
  --icon-bg:#F2F4F6;
  --icon-fg:#6B7684;
}
@media (prefers-color-scheme: dark){
  :root{
    --bg:#101012;
    --surface:#1C1C20;
    --surface-2:#2C2C32;
    --surface-2-hover:#383840;
    --text:#F2F4F5;
    --muted:#8B95A1;
    --faint:#7D8794;
    --divider:#2A2A30;
    --row-divider:rgba(255,255,255,.055);
    --row-hover:rgba(255,255,255,.03);
    --top-bg:rgba(16,16,18,.88);
    --accent:#6B94C4;
    --accent-tint-strong:rgba(107,148,196,.20);
    --accent-contrast:#101012;
    --d0-fg:#E05252;
    --d13-fg:#5B8FC9;
    --icon-bg:#2C2C32;
    --icon-fg:#8B95A1;
  }
}
*{box-sizing:border-box}
[hidden]{display:none!important}
html{-webkit-text-size-adjust:100%}
body{
  margin:0;background:var(--bg);color:var(--text);
  font-family:-apple-system,BlinkMacSystemFont,"Apple SD Gothic Neo","Pretendard","Noto Sans KR","Malgun Gothic",sans-serif;
  font-size:15px;line-height:1.5;letter-spacing:-.01em;
  word-break:keep-all;overflow-wrap:anywhere;
  -webkit-font-smoothing:antialiased;
}
a{color:inherit}
button{font:inherit;cursor:pointer}
:focus-visible{outline:2px solid var(--accent);outline-offset:2px}

.top{position:sticky;top:0;z-index:20;background:var(--top-bg);backdrop-filter:saturate(1.4) blur(16px);-webkit-backdrop-filter:saturate(1.4) blur(16px)}
.top-inner{max-width:1000px;margin:0 auto;padding:0 16px;height:56px;display:flex;align-items:center;gap:12px}
.brand{display:inline-flex;align-items:center;gap:8px;margin-right:auto;text-decoration:none;color:var(--text);white-space:nowrap}
.brand-mark{display:block;width:24px;height:24px;flex:none}
.brand-mark rect{fill:var(--accent)}
.brand-mark circle{fill:var(--accent-contrast)}
.brand-name{font-size:18px;font-weight:600;letter-spacing:-.02em;line-height:1}
.brand-sub{font-size:12px;font-weight:600;color:var(--faint);letter-spacing:-.01em;line-height:1;margin-top:2px}
.dev{display:flex;align-items:center;gap:4px;font-size:12px;font-weight:400;color:var(--muted);white-space:nowrap}
.dev a{color:var(--muted);text-decoration:none;padding:4px 2px;border-radius:8px}
.dev a:hover{color:var(--accent)}
.dev .sep{opacity:.5;user-select:none}
.coffee{display:inline-flex;align-items:center;height:32px;padding:0 12px;border-radius:999px;border:0;background:var(--surface);color:var(--accent);text-decoration:none;font-size:12px;font-weight:600;white-space:nowrap;transition:background .15s,color .15s}
.coffee:hover{background:var(--surface-2-hover)}

.wrap{max-width:1000px;margin:0 auto;padding:16px 16px 8px}
.controls{display:flex;flex-direction:column;gap:12px;margin-bottom:16px}
.search{position:relative}
.search svg{position:absolute;left:16px;top:50%;width:18px;height:18px;transform:translateY(-50%);color:var(--faint);pointer-events:none}
.search input{width:100%;height:46px;padding:0 44px;border-radius:14px;border:0;background:var(--surface);color:var(--text);font:inherit;font-size:15px;appearance:none;-webkit-appearance:none;outline:none}
.search input::placeholder{color:var(--faint)}
.search input::-webkit-search-cancel-button{display:none}
.search input:focus{box-shadow:0 0 0 2px var(--accent-tint-strong)}
.q-clear{position:absolute;right:8px;top:50%;transform:translateY(-50%);display:inline-flex;align-items:center;justify-content:center;width:32px;height:32px;padding:0;border:0;border-radius:999px;background:var(--surface-2);color:var(--muted);font-size:12px;line-height:1}
.q-clear svg{width:14px;height:14px;fill:none;stroke:currentColor;stroke-width:2;stroke-linecap:round}
.q-clear:hover{color:var(--text)}

.tabs{display:flex;align-items:center;width:100%}
.tab{position:relative;flex:1 1 0;display:inline-flex;align-items:center;justify-content:center;gap:4px;height:36px;padding:0 4px;border:0;border-radius:8px;background:transparent;color:var(--muted);font-weight:400;font-size:13.5px;white-space:nowrap;transition:color .15s}
.tab + .tab::before{content:"";position:absolute;left:0;top:50%;width:1px;height:14px;transform:translateY(-50%);background:var(--divider)}
.tab:hover{color:var(--text)}
.tab[aria-pressed="true"]{color:var(--text);font-weight:700}
.tab[aria-pressed="true"] .cnt{color:var(--accent);opacity:1}
.cnt{font-variant-numeric:tabular-nums;font-weight:400;opacity:.65;font-size:11.5px}
.divider{border:0;border-top:1px solid var(--divider);margin:0}
.chips{display:flex;align-items:center;gap:8px;overflow-x:auto;scrollbar-width:none;padding:1px}
.chips::-webkit-scrollbar{display:none}
.chip{flex:none;display:inline-flex;align-items:center;gap:4px;height:30px;padding:0 12px;border-radius:999px;border:0;background:var(--surface);color:var(--muted);font-weight:400;font-size:12px;white-space:nowrap;transition:color .15s,background .15s}
.chip:hover{color:var(--text)}
.chip[aria-pressed="true"]{background:var(--accent-tint-strong);color:var(--accent);font-weight:600}
.status{font-size:12.5px;color:var(--muted);font-weight:400;padding:0 1px;font-variant-numeric:tabular-nums}

.grid{display:flex;flex-direction:column;background:var(--surface);border-radius:20px;overflow:hidden}
.card{position:relative;display:flex;align-items:center;gap:12px;padding:12px 16px;background:transparent;cursor:pointer;transition:background .15s}
.card + .card::before{content:"";position:absolute;left:16px;right:16px;top:0;height:1px;background:var(--row-divider);pointer-events:none}
.card:hover{background:var(--row-hover)}
.pic{flex:none;width:36px;height:36px;border-radius:50%;display:inline-flex;align-items:center;justify-content:center;background:var(--icon-bg);color:var(--icon-fg)}
.pic svg{width:18px;height:18px;fill:none;stroke:currentColor;stroke-width:1.9;stroke-linecap:round;stroke-linejoin:round}
.pic svg .solid{fill:currentColor;stroke:none}
.main{flex:1;min-width:0;display:flex;flex-direction:column;gap:2px}
.title{margin:0;font-size:14.5px;font-weight:600;letter-spacing:-.025em;line-height:1.3;color:var(--text);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.prize{margin:0;font-size:13px;font-weight:400;letter-spacing:-.02em;line-height:1.3;color:var(--muted);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.meta{margin:0;display:flex;align-items:center;gap:4px;min-width:0;font-size:12.5px;letter-spacing:-.015em;line-height:1.3;color:var(--muted);white-space:nowrap;overflow:hidden;font-variant-numeric:tabular-nums}
.meta .org{flex:0 1 auto;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.meta .dot{flex:none;color:var(--faint);opacity:.7}
.meta .dday{flex:none;font-weight:600;color:var(--faint)}
.meta .dday.d-0{color:var(--d0-fg)}
.meta .dday.d-mid{color:var(--d13-fg)}
.meta .dday.d-far{color:var(--muted);font-weight:400}
.meta .dday.d-none{color:var(--faint);font-weight:400}
.meta .count{flex:none;font-variant-numeric:tabular-nums}
.meta .odds{flex:none;font-variant-numeric:tabular-nums;font-weight:600;color:var(--muted)}
.meta .cond{flex:none;font-size:11.5px;color:var(--faint);white-space:nowrap}
.card.is-open{background:var(--row-hover)}
.card.is-open .title,.card.is-open .prize{white-space:normal;overflow:visible;text-overflow:clip}
.card.is-open .meta{flex-wrap:wrap;white-space:normal;overflow:visible;row-gap:3px}
.card.is-open .meta .org{white-space:normal;overflow:visible;text-overflow:clip}
.src{flex:none;display:inline-flex;align-items:center;justify-content:center;padding:7px 13px;border-radius:10px;background:var(--surface-2);color:var(--muted);font-weight:600;font-size:13px;line-height:1.2;text-decoration:none;white-space:nowrap;transition:background .15s,color .15s}
.src:hover{background:var(--surface-2-hover);color:var(--text)}
.card.is-today .src{background:var(--accent-tint-strong);color:var(--accent)}
.card.is-today .src:hover{background:var(--accent);color:var(--accent-contrast)}

.empty{padding:48px 16px;text-align:center;border-radius:20px;background:var(--surface);color:var(--muted);font-size:13.5px;font-weight:400}
.sentinel{height:1px}
.more-wrap{display:flex;flex-direction:column;align-items:center;justify-content:center;padding:18px 0 6px}
.more{height:36px;padding:0 16px;border-radius:10px;border:0;background:var(--surface);color:var(--text);font-weight:600;font-size:13px;transition:background .15s}
.more:hover{background:var(--surface-2-hover)}
.more:disabled{opacity:.6;cursor:default}
.end{font-size:12.5px;color:var(--faint);font-weight:400;font-variant-numeric:tabular-nums}

footer{margin-top:24px;padding:16px 16px 32px;color:var(--faint);font-size:12px;text-align:center;line-height:1.7}
footer p{margin:0}
footer a{color:var(--muted);text-decoration:none;font-weight:600}
footer a:hover{color:var(--accent);text-decoration:underline}

@media (max-width:640px){
  .top-inner{padding:0 16px;gap:8px}
  .wrap{padding:16px 16px 8px}
  .brand{gap:8px}
  .brand-name{font-size:16px}
  .brand-sub{font-size:10.5px}
  .dev{font-size:10.5px;gap:4px}
  .coffee{height:28px;padding:0 12px;font-size:11px}
  .tab{height:36px;font-size:12.5px;gap:4px}
  .tab .cnt{font-size:10.5px}
  .chips{gap:4px}
  .chip{height:30px;padding:0 8px;font-size:11px;gap:4px}
  .chip .cnt{font-size:10px}
  .card{padding:12px 12px;gap:12px}
  .card + .card::before{left:12px;right:12px}
  .pic{width:32px;height:32px}
  .pic svg{width:16px;height:16px}
  .src{padding:7px 11px;font-size:12.5px}
  .search input{font-size:14.5px}
}
</style>
</head>
<body>
<header class="top">
  <div class="top-inner">
    <a class="brand" href="./index.html" aria-label="티끌모아 홈">
      <svg class="brand-mark" viewBox="0 0 32 32" width="24" height="24" aria-hidden="true">
        <rect width="32" height="32" rx="10"></rect>
        <circle cx="16" cy="17" r="2.9"></circle>
        <circle cx="10.4" cy="11" r="1.7" opacity=".72"></circle>
        <circle cx="16.2" cy="7.6" r="1.15" opacity=".5"></circle>
        <circle cx="21.8" cy="11.4" r="2" opacity=".9"></circle>
        <circle cx="9.6" cy="18.6" r="1.3" opacity=".62"></circle>
        <circle cx="22.6" cy="19.4" r="1.5" opacity=".78"></circle>
        <circle cx="14.6" cy="24" r="1.25" opacity=".58"></circle>
        <circle cx="20.2" cy="24.6" r=".95" opacity=".45"></circle>
      </svg>
      <span class="brand-name">티끌모아</span>
      <span class="brand-sub">tikkle</span>
    </a>
    <nav class="dev" aria-label="데이터 링크">
      <a href="data/events.json" target="_blank" rel="noopener">JSON</a><span class="sep" aria-hidden="true">·</span><a href="rss.xml" target="_blank" rel="noopener">RSS</a><span class="sep" aria-hidden="true">·</span><a href="llms.txt" target="_blank" rel="noopener">llms.txt</a>
    </nav>
    <a class="coffee" href="https://buymeacoffee.com/eztoolgo" target="_blank" rel="noopener noreferrer">Buy Me a Coffee</a>
  </div>
</header>

<main class="wrap">
  <section class="controls" aria-label="검색·필터">
    <div class="search">
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" aria-hidden="true"><circle cx="11" cy="11" r="7"></circle><path d="m20 20-3.2-3.2"></path></svg>
      <input id="q" type="search" inputmode="search" placeholder="기관 · 제목 · 경품 검색" autocomplete="off" aria-label="기관·제목·경품 검색">
      <button id="q-clear" class="q-clear" type="button" aria-label="검색어 지우기" hidden><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 6l12 12M18 6 6 18"></path></svg></button>
    </div>
    <div class="tabs" role="group" aria-label="매체">
      <button class="tab" type="button" data-platform="all" aria-pressed="true">전체 <span class="cnt" data-count="all"></span></button>
      <button class="tab" type="button" data-platform="instagram" aria-pressed="false">인스타 <span class="cnt" data-count="instagram"></span></button>
      <button class="tab" type="button" data-platform="youtube" aria-pressed="false">유튜브 <span class="cnt" data-count="youtube"></span></button>
      <button class="tab" type="button" data-platform="blog" aria-pressed="false">블로그 <span class="cnt" data-count="blog"></span></button>
      <button class="tab" type="button" data-platform="survey" aria-pressed="false">설문 <span class="cnt" data-count="survey"></span></button>
    </div>
    <hr class="divider" aria-hidden="true">
    <div class="chips" role="group" aria-label="빠른 필터">
      <button class="chip" type="button" data-filter="d0" aria-pressed="false">D-0 <span class="cnt" data-fcount="d0"></span></button>
      <button class="chip" type="button" data-filter="d3" aria-pressed="false">D-3 이내 <span class="cnt" data-fcount="d3"></span></button>
      <button class="chip" type="button" data-filter="under50k" aria-pressed="false">5만원 이하 <span class="cnt" data-fcount="under50k"></span></button>
      <button class="chip" type="button" data-filter="nologin" aria-pressed="false">로그인 불필요 <span class="cnt" data-fcount="nologin"></span></button>
    </div>
    <div class="status-row"><span id="status" class="status" aria-live="polite">불러오는 중…</span></div>
  </section>

  <section id="list" class="grid" aria-label="이벤트 목록"></section>
  <div class="empty" id="empty" hidden>조건에 맞는 이벤트가 없습니다.</div>
  <div id="sentinel" class="sentinel" aria-hidden="true"></div>
  <div class="more-wrap">
    <button id="more" class="more" type="button" hidden>더 보기</button>
    <span id="end" class="end" hidden></span>
  </div>
</main>

<footer>
  <p>공식 원문 링크·사실 메타데이터만 수록하며 본문·이미지 재배포는 하지 않습니다.</p>
  <p>수정·삭제 요청: <a href="https://github.com/deepstriker88/tikkle/issues" target="_blank" rel="noopener noreferrer">GitHub Issues</a> — 요청 시 즉시 해당 항목을 삭제합니다.</p>
</footer>

<script>
(() => {
  'use strict';
  const PAGE = 60;
  const PLATFORM_LABEL = {instagram: '인스타', youtube: '유튜브', blog: '블로그', survey: '설문·퀴즈'};
  const WEEKDAY = ['일', '월', '화', '수', '목', '금', '토'];
  const PLAT_ICON = {
    instagram: '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="4" y="4" width="16" height="16" rx="4.5"></rect><circle cx="12" cy="12" r="3.6"></circle><circle cx="16.6" cy="7.4" r=".7" class="solid"></circle></svg>',
    youtube: '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3.2" y="5.5" width="17.6" height="13" rx="4"></rect><path d="M10.2 9.3l4.8 2.7-4.8 2.7z" class="solid"></path></svg>',
    blog: '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="5" y="3.5" width="14" height="17" rx="3"></rect><path d="M8.5 9h7M8.5 13h7M8.5 17h4"></path></svg>',
    survey: '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="8.5"></circle><path d="M8.2 12.2l2.6 2.6 5-5.4"></path></svg>'
  };

  const state = {events: [], platform: 'all', query: '', filters: new Set(), limit: PAGE, filtered: []};

  const $ = (sel) => document.querySelector(sel);
  const listEl = $('#list');
  const statusEl = $('#status');
  const moreEl = $('#more');
  const endEl = $('#end');
  const sentinelEl = $('#sentinel');
  const emptyEl = $('#empty');
  const qEl = $('#q');
  const qClear = $('#q-clear');
  const tabs = Array.from(document.querySelectorAll('.tab'));
  const chips = Array.from(document.querySelectorAll('.chip'));
  let loading = false;
  let loadTimer = 0;

  function h(tag, cls, text) {
    const el = document.createElement(tag);
    if (cls) el.className = cls;
    if (text !== undefined && text !== null) el.textContent = text;
    return el;
  }

  function safeUrl(u) {
    return (typeof u === 'string' && /^https?:\/\//i.test(u)) ? u : '';
  }

  function fmtDeadline(s) {
    if (!s) return '';
    const p = s.split('-').map(Number);
    if (p.length !== 3 || p.some(isNaN)) return s;
    const wd = WEEKDAY[new Date(p[0], p[1] - 1, p[2]).getDay()];
    return p[0] + '.' + String(p[1]).padStart(2, '0') + '.' + String(p[2]).padStart(2, '0') + ' (' + wd + ')';
  }

  function ddayInfo(ev) {
    const d = ev.d_day;
    if (d === null || d === undefined) return {cls: 'd-none', label: '마감 미표기'};
    if (d <= 0) return {cls: 'd-0', label: 'D-0'};
    if (d <= 3) return {cls: 'd-mid', label: 'D-' + d};
    return {cls: 'd-far', label: 'D-' + d};
  }

  function flagsOf(ev) {
    const out = [];
    if (ev.is_over_50k === true) out.push('5만원 초과');
    if (ev.requires_login) out.push('로그인');
    if (ev.requires_fee) out.push('유료');
    if (ev.requires_tag) out.push('태그');
    if (ev.requires_story) out.push('스토리');
    if (ev.region_limit) out.push('지역 · ' + ev.region_limit);
    return out;
  }

  function buildCard(ev) {
    const card = h('article', 'card');
    card.dataset.platform = ev.platform || '';
    card.tabIndex = 0;
    card.setAttribute('aria-expanded', 'false');
    const titleText = ev.title || '';
    const prizeText = ev.prize || '경품 상세 원문 확인';
    card.title = titleText + ' · ' + prizeText;
    const dd = ddayInfo(ev);
    if (dd.cls === 'd-0') card.classList.add('is-today');
    const pic = h('span', 'pic pic-' + ev.platform);
    pic.setAttribute('aria-label', PLATFORM_LABEL[ev.platform] || '기타');
    pic.innerHTML = PLAT_ICON[ev.platform] || PLAT_ICON.survey;
    card.appendChild(pic);
    const main = h('div', 'main');
    const tEl = h('h3', 'title', titleText);
    tEl.title = titleText;
    main.appendChild(tEl);
    const pEl = h('p', 'prize', prizeText);
    if (ev.prize) pEl.title = ev.prize;
    main.appendChild(pEl);
    const meta = h('p', 'meta');
    const dEl = h('span', 'dday ' + dd.cls, dd.label);
    if (ev.deadline) dEl.title = '마감 ' + fmtDeadline(ev.deadline);
    meta.appendChild(dEl);
    flagsOf(ev).forEach((f) => {
      meta.appendChild(h('span', 'dot', '·'));
      meta.appendChild(h('span', 'cond', f));
    });
    meta.appendChild(h('span', 'dot', '·'));
    const org = h('span', 'org', ev.agency || '기관 미표기');
    if (ev.agency) org.title = ev.agency;
    meta.appendChild(org);
    meta.appendChild(h('span', 'dot', '·'));
    const cnt = (ev.winner_count !== null && ev.winner_count !== undefined && Number(ev.winner_count) > 0)
      ? Number(ev.winner_count).toLocaleString('ko-KR') + '명' : '미표기';
    meta.appendChild(h('span', 'count', cnt));
    if (ev.competition) {
      meta.appendChild(h('span', 'dot', '·'));
      const od = h('span', 'odds', ev.competition);
      od.title = '관측 경쟁률 ' + ev.competition +
        (ev.participants ? ' · 공개 댓글 ' + Number(ev.participants).toLocaleString('ko-KR') + '개 기준' : '') +
        (ev.competition_source ? ' (' + ev.competition_source + ')' : '');
      meta.appendChild(od);
    }
    main.appendChild(meta);
    card.appendChild(main);
    const url = safeUrl(ev.official_url);
    if (url) {
      const a = h('a', 'src', '보기');
      a.href = url;
      a.target = '_blank';
      a.rel = 'noopener noreferrer';
      a.setAttribute('aria-label', '원문 보기 (새 창)');
      a.addEventListener('click', (e) => e.stopPropagation());
      card.appendChild(a);
    }
    return card;
  }

  function setExpanded(card, open, animate) {
    const before = card.getBoundingClientRect().height;
    card.classList.toggle('is-open', open);
    card.setAttribute('aria-expanded', open ? 'true' : 'false');
    if (!animate) return;
    const after = card.getBoundingClientRect().height;
    if (after !== before && typeof card.animate === 'function') {
      card.animate(
        [{ height: before + 'px', overflow: 'hidden' }, { height: after + 'px', overflow: 'hidden' }],
        { duration: 200, easing: 'cubic-bezier(.2,.7,.3,1)' }
      );
    }
  }

  function toggleCard(card) {
    const willOpen = !card.classList.contains('is-open');
    listEl.querySelectorAll('.card.is-open').forEach((other) => {
      if (other !== card) setExpanded(other, false, true);
    });
    setExpanded(card, willOpen, true);
  }

  listEl.addEventListener('click', (e) => {
    if (e.target.closest && e.target.closest('a.src')) return;
    const card = e.target.closest ? e.target.closest('.card') : null;
    if (card && listEl.contains(card)) toggleCard(card);
  });
  listEl.addEventListener('keydown', (e) => {
    if (e.key !== 'Enter' && e.key !== ' ') return;
    const card = e.target.closest ? e.target.closest('.card') : null;
    if (!card || e.target !== card) return;
    e.preventDefault();
    toggleCard(card);
  });

  function hay(ev) {
    return ((ev.agency || '') + ' ' + (ev.title || '') + ' ' + (ev.prize || '')).toLowerCase();
  }

  function matchesBase(ev, terms) {
    if (state.platform !== 'all' && ev.platform !== state.platform) return false;
    if (terms.length) {
      const t = hay(ev);
      for (let i = 0; i < terms.length; i++) {
        if (t.indexOf(terms[i]) === -1) return false;
      }
    }
    return true;
  }

  function inD3(ev) {
    return ev.d_day !== null && ev.d_day !== undefined && ev.d_day >= 0 && ev.d_day <= 3;
  }

  function matchesFilters(ev) {
    if (state.filters.has('d0') && ev.d_day !== 0) return false;
    if (state.filters.has('d3') && !inD3(ev)) return false;
    if (state.filters.has('under50k') && ev.is_over_50k !== false) return false;
    if (state.filters.has('nologin') && ev.requires_login !== false) return false;
    return true;
  }

  function updateChipCounts(base) {
    const c = {
      d0: base.filter((e) => e.d_day === 0).length,
      d3: base.filter(inD3).length,
      under50k: base.filter((e) => e.is_over_50k === false).length,
      nologin: base.filter((e) => e.requires_login === false).length
    };
    Object.keys(c).forEach((k) => {
      const el = document.querySelector('[data-fcount="' + k + '"]');
      if (el) el.textContent = c[k].toLocaleString('ko-KR');
    });
  }

  function cancelPendingLoad() {
    if (loadTimer) { clearTimeout(loadTimer); loadTimer = 0; }
    loading = false;
    moreEl.disabled = false;
  }

  function updateMore() {
    const total = state.filtered.length;
    if (total === 0) {
      moreEl.hidden = true;
      endEl.hidden = true;
      return;
    }
    const remain = total - Math.min(state.limit, total);
    if (remain > 0) {
      moreEl.hidden = false;
      moreEl.disabled = false;
      moreEl.textContent = '더 보기 · 남은 ' + remain.toLocaleString('ko-KR') + '건';
      endEl.hidden = true;
    } else {
      moreEl.hidden = true;
      endEl.hidden = false;
      endEl.textContent = '모든 이벤트를 불러왔습니다 · ' + total.toLocaleString('ko-KR') + '건';
    }
  }

  function appendRange(from, to) {
    const frag = document.createDocumentFragment();
    for (let i = from; i < to && i < state.filtered.length; i++) frag.appendChild(buildCard(state.filtered[i]));
    listEl.appendChild(frag);
  }

  function loadMore() {
    if (loading) return;
    if (state.limit >= state.filtered.length) return;
    loading = true;
    moreEl.disabled = true;
    moreEl.textContent = '불러오는 중...';
    loadTimer = setTimeout(() => {
      loadTimer = 0;
      const from = state.limit;
      state.limit = Math.min(state.limit + PAGE, state.filtered.length);
      appendRange(from, state.limit);
      loading = false;
      moreEl.disabled = false;
      updateMore();
    }, 30);
  }

  function fillViewportIfNeeded() {
    if (loading || state.limit >= state.filtered.length) return;
    const r = sentinelEl.getBoundingClientRect();
    if (r.top <= window.innerHeight + 320) loadMore();
  }

  function render(reset) {
    if (reset) {
      cancelPendingLoad();
      state.limit = PAGE;
    }
    listEl.replaceChildren();
    const f = state.filtered;
    if (f.length === 0) {
      emptyEl.hidden = false;
      statusEl.textContent = '0건 · 마감 임박순';
      moreEl.hidden = true;
      endEl.hidden = true;
      return;
    }
    emptyEl.hidden = true;
    appendRange(0, state.limit);
    statusEl.textContent = f.length.toLocaleString('ko-KR') + '건 · 마감 임박순';
    updateMore();
    if (reset) requestAnimationFrame(fillViewportIfNeeded);
  }

  function compute(reset) {
    const terms = state.query.trim().toLowerCase().split(/\s+/).filter(Boolean);
    const base = state.events.filter((ev) => matchesBase(ev, terms));
    state.filtered = base.filter(matchesFilters);
    updateChipCounts(base);
    render(reset !== false);
  }

  let qTimer = 0;
  qEl.addEventListener('input', () => {
    qClear.hidden = qEl.value.length === 0;
    clearTimeout(qTimer);
    qTimer = setTimeout(() => {
      state.query = qEl.value;
      compute(true);
    }, 70);
  });
  qClear.addEventListener('click', () => {
    qEl.value = '';
    qClear.hidden = true;
    state.query = '';
    compute(true);
    qEl.focus();
  });

  tabs.forEach((tab) => tab.addEventListener('click', () => {
    state.platform = tab.dataset.platform;
    tabs.forEach((t) => t.setAttribute('aria-pressed', t === tab ? 'true' : 'false'));
    compute(true);
  }));

  chips.forEach((chip) => chip.addEventListener('click', () => {
    const k = chip.dataset.filter;
    if (state.filters.has(k)) state.filters.delete(k);
    else state.filters.add(k);
    chip.setAttribute('aria-pressed', state.filters.has(k) ? 'true' : 'false');
    compute(true);
  }));

  moreEl.addEventListener('click', loadMore);

  if ('IntersectionObserver' in window) {
    const io = new IntersectionObserver((entries) => {
      for (let i = 0; i < entries.length; i++) {
        if (entries[i].isIntersecting) { loadMore(); break; }
      }
    }, {rootMargin: '320px 0px'});
    io.observe(sentinelEl);
  } else {
    window.addEventListener('scroll', fillViewportIfNeeded, {passive: true});
  }

  function setTabCounts() {
    const c = {all: state.events.length, instagram: 0, youtube: 0, blog: 0, survey: 0};
    state.events.forEach((ev) => {
      if (c[ev.platform] !== undefined) c[ev.platform]++;
    });
    Object.keys(c).forEach((k) => {
      const el = document.querySelector('[data-count="' + k + '"]');
      if (el) el.textContent = c[k].toLocaleString('ko-KR');
    });
  }

  fetch('data/events.json')
    .then((r) => {
      if (!r.ok) throw new Error('HTTP ' + r.status);
      return r.json();
    })
    .then((data) => {
      if (!Array.isArray(data)) throw new Error('invalid data');
      data.sort((a, b) => String(a.deadline || '9999-99-99').localeCompare(String(b.deadline || '9999-99-99')));
      state.events = data;
      setTabCounts();
      compute(true);
    })
    .catch((err) => {
      console.error(err);
      statusEl.textContent = '데이터를 불러오지 못했습니다.';
      emptyEl.hidden = false;
      emptyEl.textContent = '데이터를 불러오지 못했습니다.';
    });
})();
</script>
</body>
</html>
"""


# ──────────────────────────────────────────────────────────────
# 빌드
# ──────────────────────────────────────────────────────────────
def build(source: Path | str = DEFAULT_SOURCE, out_dir: Path | str = DEFAULT_OUT,
          deny_path: Path | str = DENYLIST_PATH, base_url: str = DEFAULT_BASE_URL,
          rss_limit: int = RSS_SUMMARY_LIMIT, min_events: int = 200,
          radar_rss_limit: int = RADAR_RSS_LIMIT) -> dict:
    source = Path(source)
    out_dir = Path(out_dir)
    deny_path = Path(deny_path)

    raw = json.loads(source.read_text(encoding="utf-8"))
    if not isinstance(raw, list):
        raise AssertionError(f"SSOT {source} 가 배열이 아닙니다")

    events = []
    for ev in raw:
        norm = normalize_event(ev)
        if norm is not None:
            events.append(norm)
    events.sort(key=_sort_key)
    # 중복 id/URL 방지
    seen_ids, seen_urls, uniq = set(), set(), []
    for ev in events:
        if ev["id"] and ev["id"] in seen_ids:
            continue
        if ev["official_url"] in seen_urls:
            continue
        seen_ids.add(ev["id"])
        seen_urls.add(ev["official_url"])
        uniq.append(ev)
    events = uniq

    counts = {p: sum(1 for e in events if e["platform"] == p) for p in PLATFORMS}
    closing = [e for e in events if e["d_day"] is not None and 0 <= e["d_day"] <= 3]
    d_counts = {d: sum(1 for e in events if e["d_day"] == d) for d in (0, 1, 2, 3)}
    generated_at = compute_generated_at(events)
    base_url = base_url if base_url.endswith("/") else base_url + "/"

    meta = {
        "name": SERVICE,
        "tagline": "한국 공식 경품·이벤트 실시간 모음 피드",
        "generated_at": generated_at,
        "total": len(events),
        "platforms": counts,
        "d0": d_counts[0],
        "d1": d_counts[1],
        "d2": d_counts[2],
        "d3": d_counts[3],
        "closing_soon": len(closing),
        "deadline_unknown": sum(1 for e in events if e["d_day"] is None),
        "over_50k": sum(1 for e in events if e["is_over_50k"] is True),
        "under_50k_est": sum(1 for e in events if e["is_over_50k"] is False),
        "requires_login": sum(1 for e in events if e["requires_login"]),
        "no_login_est": sum(1 for e in events if e["requires_login"] is False),
        "update_schedule": "매일 03:00 KST (UTC 18:00)",
        "base_url": base_url,
        "support_url": SUPPORT_URL,
        "files": {
            "index": "index.html",
            "llms": "llms.txt",
            "rss": "rss.xml",
            "events": "data/events.json",
            "instagram": "data/instagram.json",
            "youtube": "data/youtube.json",
            "blog": "data/blog.json",
            "survey": "data/survey.json",
            "closing_soon": "data/closing_soon.json",
            "meta": "data/meta.json",
        },
    }

    # 가드: 빈/급감 산출물로 사이트를 덮어쓰지 않는다(최소 200건 + 직전 total의 50% 이상).
    MIN_PUBLIC_BUILD = int(min_events)
    prev_total = 0
    _mp = out_dir / "data" / "meta.json"
    if _mp.exists():
        try:
            prev_total = int(json.loads(_mp.read_text(encoding="utf-8")).get("total") or 0)
        except Exception:
            prev_total = 0
    if len(events) < MIN_PUBLIC_BUILD or (prev_total >= MIN_PUBLIC_BUILD and len(events) < int(prev_total * 0.5)):
        raise AssertionError(
            f"[guard] public site 이벤트 {len(events)}건 < 최소 {MIN_PUBLIC_BUILD}/직전 {prev_total}건의 50% — 산출물 미갱신")

    out_dir.mkdir(parents=True, exist_ok=True)
    data_dir = out_dir / "data"
    data_dir.mkdir(parents=True, exist_ok=True)

    radar = build_radar(events, generated_at)
    meta["radar_count"] = radar["count"]
    meta["files"]["radar"] = "data/radar.json"
    # 레이더 RSS 를 data/ 아래에 둔다 — daily-update.yml 이 public_site/data/*.json 만 cp 하고
    # `git add index.html llms.txt rss.xml data` 로 커밋하는 구조라서(워크플로 변경 불가),
    # 아래에서 저장소 루트 data/rss_radar.xml 로 미러링하면 워크플로 그대로도 매일 갱신된다.
    meta["files"]["radar_rss"] = "data/rss_radar.xml"
    meta["files"]["robots"] = "robots.txt"

    outputs: dict[str, str] = {
        "index.html": INDEX_HTML if INDEX_HTML.endswith("\n") else INDEX_HTML + "\n",
        "llms.txt": build_llms(events, base_url, generated_at, limit=rss_limit),
        "rss.xml": build_rss(events, base_url, generated_at, limit=rss_limit, summary_only=True),
        "robots.txt": build_robots(),
        "data/rss_radar.xml": build_rss(radar["items"], base_url, generated_at, limit=radar_rss_limit),
        "data/events.json": _dump_compact(events),
        "data/closing_soon.json": _dump_compact(closing),
        "data/radar.json": json.dumps(radar, ensure_ascii=False, indent=1) + "\n",
        "data/meta.json": json.dumps(meta, ensure_ascii=False, indent=2) + "\n",
    }
    for p in PLATFORMS:
        outputs[f"data/{p}.json"] = _dump_compact([e for e in events if e["platform"] == p])

    changed = []
    for rel, text in outputs.items():
        if _write_if_changed(out_dir / rel, text):
            changed.append(rel)

    # Pages 루트 미러: 저장소 안에서 빌드했을 때만(= .git 이 보일 때) 저장소 루트 data/rss_radar.xml 로
    # 같은 내용을 쓴다. daily-update.yml 의 `git add index.html llms.txt rss.xml data` 가 이 파일을
    # 함께 커밋하므로, 워크플로를 바꾸지 않아도 라이브 https://<pages>/tikkle/data/rss_radar.xml 이 404 나지 않는다.
    _root = _find_repo_root(out_dir)
    if _root is not None and (_root / "data").is_dir():
        if _write_if_changed(_root / "data" / "rss_radar.xml", outputs["data/rss_radar.xml"]):
            changed.append("repo-root:data/rss_radar.xml")
    # Pages 루트 미러: robots.txt 도 같이 맞춰 둔다(daily-update.yml 은 안 덮어쓰므로 루트 파일이 유지된다).
    if _root is not None:
        if _write_if_changed(_root / "robots.txt", outputs["robots.txt"]):
            changed.append("repo-root:robots.txt")

    deny = Deny(deny_path)
    vres = validate_out_dir(out_dir, deny, rss_limit=rss_limit, base_url=base_url,
                            radar_rss_limit=radar_rss_limit)

    return {
        "ok": True,
        "out_dir": str(out_dir),
        "source": str(source),
        "base_url": base_url,
        "generated_at": generated_at,
        "total": len(events),
        "platforms": counts,
        "d0": d_counts[0],
        "d1": d_counts[1],
        "closing_soon": len(closing),
        "rss_items": vres["rss_items"],
        "json_files": vres["json_files"],
        "files": vres["files"],
        "changed_this_run": changed,
        "denylist": "0 hits (assert ok)",
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="tikkle 정적 사이트 빌더 (public_events.json → public_site/)")
    ap.add_argument("--source", default=str(DEFAULT_SOURCE), help="SSOT public_events.json 경로")
    ap.add_argument("--out-dir", default=str(DEFAULT_OUT), help="출력 디렉터리 (기본 scripts/event_pipeline/public_site)")
    ap.add_argument("--denylist", default=str(DENYLIST_PATH), help="public_denylist.json 경로")
    ap.add_argument("--base-url", default=DEFAULT_BASE_URL, help="사이트 기준 URL (RSS channel link)")
    ap.add_argument("--rss-limit", type=int, default=RSS_SUMMARY_LIMIT, help="RSS 요약 수록 최대 건수 (기본 20)")
    args = ap.parse_args()
    res = build(source=args.source, out_dir=args.out_dir, deny_path=args.denylist,
                base_url=args.base_url, rss_limit=args.rss_limit)
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
