# -*- coding: utf-8 -*-
"""소스별 0토큰 파서 — 응답 텍스트(JSON/HTML) → 표준 후보 dict 리스트.

후보 dict 키: org, title, prize, winners, deadline, announce, how, url, note,
             steps(list), channel, extra_flags(list), media_hint(str|None)
"""
from __future__ import annotations

import datetime
import html
import json
import re
import urllib.parse
from urllib.parse import urljoin

from lxml import html as LH

import common as cm
from common import clean, parse_date, clean_agency


def C(**kw) -> dict:
    base = {
        "org": "", "title": "", "prize": "", "winners": "", "deadline": "", "announce": "",
        "how": "", "url": "", "note": "", "steps": [], "channel": "",
        "extra_flags": [], "media_hint": None,
    }
    base.update(kw)
    for k in ("org", "title", "prize", "winners", "how", "url", "note", "channel"):
        base[k] = clean(base.get(k))
    # 기관명 자리에 제목 앞부분 서술어가 깨져 들어온 경우(예: '신규 친구추가시', '매일 12시')는 기관 필드에서 비운다
    base["org"] = clean(clean_agency(base.get("org"), base.get("title")))
    return base


# ──────────────────────────────────────────────────────────────
# 1) 오늘의 줍줍판 (joopjoop) JSON
# ──────────────────────────────────────────────────────────────
def parse_joopjoop(text: str, today) -> list[dict]:
    d = json.loads(text)
    items = d.get("events", []) if isinstance(d, dict) else d
    out = []
    for it in items or []:
        out.append(C(
            org=it.get("org") or it.get("host") or "",
            title=it.get("title") or "",
            prize=it.get("prize") or it.get("reward") or "",
            winners=it.get("who") or it.get("winners") or "",
            deadline=parse_date(it.get("deadline") or it.get("end") or "", today) or (it.get("deadline") or ""),
            announce=it.get("announce") or "",
            how=" ".join(str(x) for x in [it.get("cat"), it.get("authLabel")] if x),
            url=it.get("url") or it.get("link") or "",
            channel=it.get("cat") or "",
            note=clean(f"src={it.get('src', '')} auth={it.get('auth', '')} flags={it.get('flags', '')}"),
            extra_flags=(["login"] if str(it.get("auth", "")).lower() in ("login", "required") else []),
        ))
    return out


# ──────────────────────────────────────────────────────────────
# 2) 딸깍 (ddalkak) JSON
# ──────────────────────────────────────────────────────────────
def parse_ddalkak(text: str, today) -> list[dict]:
    d = json.loads(text)
    items = d.get("events", []) if isinstance(d, dict) else d
    out = []
    for it in items or []:
        host = it.get("host") or {}
        host_name = host.get("name", "") if isinstance(host, dict) else str(host)
        prizes = it.get("prizes") or []
        p_str = ", ".join(
            f"{p.get('name', '')}×{p.get('winners', '')}" for p in prizes[:3] if isinstance(p, dict)
        )
        req = it.get("requires") or {}
        ef = []
        if req.get("login") or req.get("identityVerification"):
            ef.append("login")
        if req.get("captcha"):
            ef.append("captcha")
        if req.get("appInstall"):
            ef.append("fee")
        out.append(C(
            org=host_name,
            title=it.get("title") or "",
            prize=p_str or clean(f"{it.get('totalWinners', '')}명"),
            winners=str(it.get("totalWinners") or ""),
            deadline=parse_date(it.get("endsAt") or "", today) or (it.get("endsAt") or ""),
            announce="",
            how=clean(f"{it.get('entryType', '')} {it.get('channel', '')} {it.get('eligibility') or ''}"),
            url=it.get("page") or it.get("url") or "",
            channel=clean(it.get("channel")),
            note=clean(f"eligibility={it.get('eligibility') or ''} estMinutes={it.get('estMinutes')}"),
            extra_flags=ef,
        ))
    return out


# ──────────────────────────────────────────────────────────────
# 3) 프리티켓 deals.json
# ──────────────────────────────────────────────────────────────
def parse_freeticket_json(text: str, today) -> list[dict]:
    d = json.loads(text)
    items = d.get("deals", []) if isinstance(d, dict) else d
    out = []
    for it in items or []:
        ef = []
        if it.get("requires_signup"):
            ef.append("fee")
        out.append(C(
            org=it.get("organizer") or "",
            title=it.get("title") or it.get("name") or (clean(f"{it.get('prize') or ''} 이벤트") if it.get("prize") else ""),
            prize=clean(f"{it.get('prize') or ''} {it.get('prize_detail') or ''}"),
            winners=str(it.get("winners") or ""),
            deadline=parse_date(it.get("deadline") or "", today) or (it.get("deadline") or ""),
            announce=it.get("announcement") or "",
            how=" → ".join(str(x) for x in (it.get("how_to_enter") or [])),
            url=it.get("page_url") or it.get("url") or "",
            channel=clean(it.get("category")),
            note=clean(f"{it.get('eligibility') or ''} | {it.get('deadline_label') or ''} | "
                       f"signup={it.get('requires_signup')}"),
            extra_flags=ef,
        ))
    return out


# ──────────────────────────────────────────────────────────────
# 4) 날마다.이벤트 (nalmada) JSON
# ──────────────────────────────────────────────────────────────
def parse_nalmada(text: str, today) -> list[dict]:
    d = json.loads(text)
    items = d.get("events", []) if isinstance(d, dict) else d
    out = []
    for it in items or []:
        ef = []
        if it.get("requiresLogin") is True:
            ef.append("login")
        out.append(C(
            org=it.get("organizer") or "",
            title=it.get("title") or "",
            prize=clean(f"{it.get('reward') or ''} {(('× ' + str(it.get('winnerCount')) + '명') if it.get('winnerCount') else '')}"),
            winners=str(it.get("winnerCount") or ""),
            deadline=parse_date(it.get("deadline") or "", today) or (it.get("deadline") or ""),
            announce=parse_date(it.get("announcementDate") or "", today),
            how=" ".join(str(x) for x in (it.get("tags") or []) if x),
            url=it.get("sourceUrl") or it.get("url") or "",
            channel=" ".join(str(x) for x in (it.get("tags") or []) if x),
            note=clean(f"{it.get('type') or ''} | {it.get('tip') or ''} | {it.get('announcementText') or ''}"),
            extra_flags=ef,
        ))
    return out


# ──────────────────────────────────────────────────────────────
# 5) 한푼줍줍 (hanpun.xyz/index.html) — <article class="card">
# ──────────────────────────────────────────────────────────────
_ATTR_RE = re.compile(r'([a-zA-Z0-9_-]+)="([^"]*)"')


def parse_hanpun(text: str, today) -> list[dict]:
    out = []
    for m in re.finditer(r'<article\b[^>]*class="card[^"]*"[^>]*>', text):
        tag = m.group(0)
        attrs = dict(_ATTR_RE.findall(tag))
        end = len(text)
        nxt = text.find("<article", m.end())
        block = text[m.end(): nxt if nxt != -1 else end]
        title_m = re.search(r'<h3[^>]*class="card-title"[^>]*>\s*<a[^>]*>(.*?)</a>', block, re.S)
        title = clean(re.sub(r"<[^>]+>", "", title_m.group(1))) if title_m else ""
        if not title:
            title = clean(attrs.get("data-text", ""))[:120]
        host_m = re.search(r'<span class="host"[^>]*title="([^"]*)"', block)
        org = clean(host_m.group(1)) if host_m else ""
        prize_m = re.search(r'<dd class="prize"[^>]*>(.*?)</dd>', block, re.S)
        prize = clean(re.sub(r"<[^>]+>", "", prize_m.group(1))) if prize_m else ""
        ann_m = re.search(r'<dd class="announce"[^>]*>(.*?)</dd>', block, re.S)
        ann = clean(re.sub(r"<[^>]+>", "", ann_m.group(1))) if ann_m else attrs.get("data-ann", "")
        join_m = re.search(r'<a[^>]*class="join"[^>]*href="([^"]+)"', block)
        if not join_m:
            join_m = re.search(r'<a[^>]*href="([^"]+)"[^>]*class="join"', block)
        url = html.unescape(join_m.group(1)) if join_m else ""
        if not url and attrs.get("data-detail"):
            url = "https://hanpun.xyz" + attrs["data-detail"]
        how = attrs.get("data-how", "")
        ch = attrs.get("data-ch", "")
        w_raw = str(attrs.get("data-winners", "") or "").strip()
        winner_s = "" if w_raw in ("0", "0명") else w_raw  # 0 은 '0명'이 아니라 '미공개'
        # 관측 경쟁률(한푼줍줍이 공개 댓글 수로 집계한 값): data-odds(댓글/당첨) + igstat 댓글 수
        obs_odds = None
        try:
            od = str(attrs.get("data-odds", "") or "").strip()
            if od and float(od) > 0:
                obs_odds = float(od)
        except Exception:
            obs_odds = None
        obs_comments = None
        cm_m = re.search(r'class="igstat"[^>]*title="[^"]*?댓글\s*([0-9,]+)\s*개', block)
        if cm_m:
            try:
                obs_comments = int(cm_m.group(1).replace(",", ""))
            except Exception:
                obs_comments = None
        obs_winners = None
        if obs_odds and obs_comments:
            obs_winners = int(re.search(r'당첨\s*([0-9,]+)\s*명', block).group(1).replace(",", "")) if re.search(r'당첨\s*([0-9,]+)\s*명', block) else None
        out.append(C(
            obs_odds=obs_odds,
            obs_comments=obs_comments,
            obs_winners=obs_winners,
            org=org,
            title=title,
            prize=prize,
            winners=winner_s,
            deadline=parse_date(attrs.get("data-end", ""), today),
            announce=parse_date(ann, today) if ann else "",
            how=f"{how} ({ch})",
            url=url,
            channel=f"{ch} {attrs.get('data-kind', '')} {attrs.get('data-group', '')}",
            note=clean(f"region={attrs.get('data-region', '')} needs={attrs.get('data-needs', '')} "
                       f"nosignup={attrs.get('data-nosignup', '')}"),
            extra_flags=(["region"] if attrs.get("data-region") else []),
        ))
    return out


# ──────────────────────────────────────────────────────────────
# 6) 오늘의 줍줍 (todayjupjup) JSON
# ──────────────────────────────────────────────────────────────
def parse_todayjupjup(text: str, today) -> list[dict]:
    d = json.loads(text)
    items = d.get("events", []) if isinstance(d, dict) else d
    out = []
    for e in items or []:
        how = clean(e.get("how"))
        ef = []
        if how in ("카카오 로그인", "네이버 로그인", "회원 로그인", "본인인증", "앱"):
            ef.append("login")
        out.append(C(
            org=e.get("org") or "",
            title=e.get("title") or "",
            prize=e.get("reward") or "",
            winners=e.get("winners") or "",
            deadline=parse_date(e.get("deadline") or "", today) or clean(e.get("deadline")),
            announce=clean(e.get("announced")),
            how=how,
            url=e.get("url") or "",
            channel=e.get("channel") or "",
            note=clean(f"note={e.get('note') or ''} category={e.get('category') or ''} type={e.get('type') or ''}"),
            extra_flags=ef,
        ))
    return out


# ──────────────────────────────────────────────────────────────
# 7/8) 이벤트하우스 (인스타 / 블로그)
# ──────────────────────────────────────────────────────────────
def parse_eventhouse(text: str, today, media_hint: str) -> list[dict]:
    out = []
    try:
        doc = LH.fromstring(text)
    except Exception:
        return out
    rows = doc.xpath('//div[contains(@class,"list_row") and @data-eh-inline-no]')
    dets = doc.xpath('//div[contains(@class,"eh-point-detail")]')
    detmap = {dd.get("id"): dd for dd in dets if dd.get("id")}
    for r in rows:
        no = r.get("data-eh-inline-no")
        pop = r.xpath('.//a[contains(@class,"eh-number-popup")]')
        evtitle = clean(pop[0].get("data-event-title")) if pop else ""
        comp_el = r.xpath('.//span[contains(@class,"eh-company-desktop")]/strong')
        comp = clean(comp_el[0].text_content()) if comp_el else ""
        title = evtitle
        m = re.match(r"^\[(.*?)\]\s*(.*)$", evtitle)
        if m:
            comp = comp or clean(m.group(1))
            title = clean(m.group(2))
        if not title:
            subj_el = r.xpath('.//div[contains(@class,"list_subject")]')
            title = clean(subj_el[0].text_content()) if subj_el else ""
        title = title.rstrip("!").strip()
        cnt = r.xpath('.//sup[contains(@class,"eh-u-prize-count")]')
        wincnt = clean(cnt[0].text_content()) if cnt else ""
        cats = clean(r.xpath('.//div[contains(@class,"list_cates")]')[0].text_content()) if r.xpath('.//div[contains(@class,"list_cates")]') else ""
        dday = r.xpath('.//span[contains(@class,"eh-list-dday-normal")]')
        dl = parse_date(clean(dday[0].text_content()), today) if dday else ""
        gift = r.xpath('.//div[contains(@class,"list_gift")]')
        gift = clean(gift[0].text_content()) if gift else ""
        stlabel = ""
        if r.xpath('.//span[contains(@class,"eh-list-entry-status")]'):
            stlabel = clean(r.xpath('.//span[contains(@class,"eh-list-entry-status")]')[0].text_content())
        det = detmap.get(r.get("data-eh-inline-slot"))
        prize_lines, start_d, end_d, ann_d, steps_d, channels_d = [], "", "", "", [], []
        ended = False
        if det is not None:
            for bad in det.xpath(".//style|.//script"):
                bad.drop_tree()
            for li in det.xpath('.//li[.//span[contains(@class,"eh-gift-name")]]'):
                nm = li.xpath('.//span[contains(@class,"eh-gift-name")]')
                pp = li.xpath('.//span[contains(@class,"eh-gift-people")]')
                line = (clean(nm[0].text_content()) if nm else "") + (" " + clean(pp[0].text_content()) if pp else "")
                if line.strip():
                    prize_lines.append(line.strip())
            if not prize_lines:
                for nm in det.xpath('.//span[contains(@class,"eh-gift-name")]'):
                    prize_lines.append(clean(nm.text_content()))
            dts = [re.sub(r"\(.*?\)", "", clean(x.text_content())).strip()
                   for x in det.xpath('.//div[contains(@class,"eh-cat-slim-dates")]/div/strong')]
            if len(dts) >= 3:
                start_d, end_d, ann_d = parse_date(dts[0], today), parse_date(dts[1], today), parse_date(dts[2], today)
            elif len(dts) == 2:
                start_d, end_d = parse_date(dts[0], today), parse_date(dts[1], today)
            steps_d = [clean(li.text_content()) for li in det.xpath('.//ol[contains(@class,"eh-method-steps")]/li')]
            channels_d = [a.get("title") for a in det.xpath('.//nav[contains(@class,"eh-detail-channel-links")]/a[@title]')]
        if not end_d:
            end_d = dl
        src_url = f"https://www.eventhouse.kr/sites/catalog.php?no={no}"
        note = "채널: " + ", ".join([c for c in channels_d if c]) + " | 응모단계: " + " / ".join(steps_d)
        if stlabel:
            note = "상태: " + stlabel + " | " + note
        out.append(C(
            org=comp, title=title,
            prize=" / ".join([p for p in prize_lines if p]) or gift,
            winners=wincnt, deadline=end_d, announce=ann_d,
            how=(cats + (" " + stlabel if stlabel else "")).strip(),
            url=src_url, channel=cats + (" " + gift if gift else ""),
            note=note[:500], steps=steps_d, media_hint=media_hint,
        ))
    return out


# ──────────────────────────────────────────────────────────────
# 9) 모두모아 (modumoai ?f=today)
# ──────────────────────────────────────────────────────────────
def parse_modumoai(text: str, today) -> list[dict]:
    out = []
    try:
        doc = LH.fromstring(text)
    except Exception:
        return out
    seen_ids = set()
    for c in doc.xpath('//article[contains(@class,"event-card")]'):
        did = c.get("data-id")
        if did in seen_ids:
            continue
        seen_ids.add(did)
        a = c.xpath('.//h3//a')
        title = clean(a[0].text_content()) if a else ""
        org = clean(c.xpath('.//div[contains(@class,"ec-head")]')[0].text_content()) if c.xpath('.//div[contains(@class,"ec-head")]') else ""
        reward = clean(c.xpath('.//span[contains(@class,"ec-name")]')[0].text_content()) if c.xpath('.//span[contains(@class,"ec-name")]') else ""
        how_el = c.xpath('.//div[contains(@class,"ec-how")]')
        how = " · ".join(clean(x.text_content()) for x in how_el[0].xpath("./*") if clean(x.text_content())) if how_el else ""
        org_span = c.xpath('.//span[contains(@class,"ec-org")]')
        winners = ""
        if org_span:
            on = org_span[0].xpath('.//b[contains(@class,"ec-on")]')
            if on:
                winners = clean(on[0].text_content())
            org = clean(org_span[0].text_content())
            if winners and org.startswith(winners):
                org = org[len(winners):].strip()
        out.append(C(
            org=org, title=title, prize=reward, winners=winners,
            deadline=parse_date(c.get("data-deadline") or "", today),
            how=how, url=f"https://modumoai.com/deal/{did}/",
            channel=c.get("data-tags", ""),
            note=clean(f"category={c.get('data-category') or ''} tags={c.get('data-tags') or ''}"),
        ))
    for p in doc.xpath('//ol[@id="picks-list"]//li[contains(@class,"coupon")]'):
        did = p.get("data-pick")
        if did in seen_ids:
            continue
        seen_ids.add(did)
        a = p.xpath('.//h3//a')
        spans = a[0].xpath("./span") if a else []
        title = clean(spans[0].text_content()) if spans else (clean(a[0].text_content()) if a else "")
        org_el = p.xpath('.//h3//a//span[contains(@class,"text-slate-700")]')
        org = clean(org_el[0].text_content()) if org_el else ""
        out.append(C(
            org=org, title=title, prize=title, winners="", deadline=parse_date(p.get("data-deadline") or "", today),
            url=f"https://modumoai.com/deal/{did}/", channel="오늘의 추천",
            note=clean("picks: " + " ".join(p.text_content().split())[:160]),
        ))
    return out


# ──────────────────────────────────────────────────────────────
# 10) 프리티켓 HTML
# ──────────────────────────────────────────────────────────────
def parse_freeticket_html(text: str, today) -> list[dict]:
    out = []
    try:
        doc = LH.fromstring(text)
    except Exception:
        return out
    for r in doc.xpath('//article[contains(@class,"deal-row")]'):
        org_el = r.xpath('.//p[contains(@class,"organizer")]')
        org = re.sub(r"신규$", "", clean(org_el[0].text_content()) if org_el else "").strip()
        a = r.xpath('.//h3[contains(@class,"benefit")]/a')
        title = clean(a[0].text_content()) if a else ""
        step_el = r.xpath('.//p[contains(@class,"row-steps")]')
        step = clean(step_el[0].text_content()) if step_el else ""
        facts = {}
        for div in r.xpath('.//dl[contains(@class,"facts")]/div'):
            dts, dds = div.xpath("./dt"), div.xpath("./dd")
            if dts and dds:
                facts[clean(dts[0].text_content())] = clean(dds[0].text_content())
        deal_id = r.get("data-deal") or ""
        out.append(C(
            org=org, title=title, prize=facts.get("경품", ""),
            winners=(r.get("data-winners") or ""),
            deadline=parse_date((r.get("data-ends") or "")[:10], today),
            how=step,
            url=f"https://freeticket.co.kr/deal/{deal_id}/",
            channel=clean(f"{r.get('data-category') or ''} {r.get('data-method') or ''}"),
            note=clean(f"참여자격: {facts.get('참여 자격', '')} | 난이도: {facts.get('난이도', '')}"),
        ))
    return out


# ──────────────────────────────────────────────────────────────
# 11) 혜택나침반 (yoochane.kr/surveys/)
# ──────────────────────────────────────────────────────────────
def parse_yoochane(text: str, today) -> list[dict]:
    out = []
    try:
        doc = LH.fromstring(text)
    except Exception:
        return out
    for it in doc.xpath('//article[contains(@class,"hn-lp-item")]'):
        te = it.xpath('.//h2[contains(@class,"hn-lp-title")]//a')
        title = clean(te[0].text_content()) if te else ""
        link = te[0].get("href") if te else ""
        org_el = it.xpath('.//p[contains(@class,"hn-lp-org")]')
        org = re.sub(r"^주최\s*·\s*", "", clean(org_el[0].text_content()) if org_el else "")
        ben_el = it.xpath('.//p[contains(@class,"hn-lp-benefit")]')
        benefit = re.sub(r"^🎁\s*", "", clean(ben_el[0].text_content()) if ben_el else "")
        caution_el = it.xpath('.//span[contains(@class,"hn-lp-caution")]')
        caution = clean(caution_el[0].text_content()) if caution_el else ""
        out.append(C(
            org=org, title=title, prize=benefit, winners="",
            deadline=parse_date(it.get("data-deadline") or "", today),
            how=it.get("data-type") or "", url=link,
            channel=it.get("data-cat", ""),
            note=clean(f"주의: {caution} | type={it.get('data-type') or ''} easy={it.get('data-easy') or ''} "
                       f"left={it.get('data-left') or ''}"),
            extra_flags=(["region"] if ("지역" in caution or "거주" in caution or "시민" in caution) else []),
        ))
    return out


# ──────────────────────────────────────────────────────────────
# 12) 이벤트로 (eventro.kr) — 인라인 const EVENTS
# ──────────────────────────────────────────────────────────────
def parse_eventro(text: str, today) -> list[dict]:
    out = []
    i = text.find("const EVENTS = ")
    if i < 0:
        return out
    j = text.find("];", i)
    try:
        arr = json.loads(text[i + len("const EVENTS = "): j + 1])
    except Exception:
        return out
    for e in arr:
        out.append(C(
            org=e.get("host") or "", title=e.get("title") or "",
            prize=e.get("prize") or "", winners=str(e.get("winners") or ""),
            deadline=parse_date(e.get("end") or "", today),
            announce=parse_date(e.get("announce") or "", today),
            how=(str(e.get("type") or "") + " · " + " → ".join(str(x) for x in (e.get("steps") or []))).strip(" ·"),
            url=e.get("link") or "",
            channel=clean(e.get("platform")),
            note=clean(f"acct={e.get('acct') or ''} price={e.get('price') or 0} label={e.get('label') or ''} "
                       f"search={e.get('search') or ''}" if not e.get("link") else
                       f"acct={e.get('acct') or ''} price={e.get('price') or 0} label={e.get('label') or ''}"),
            steps=e.get("steps") or [],
        ))
    return out


# ──────────────────────────────────────────────────────────────
# 13) 썰박스 (ssulbox.com/events/)
# ──────────────────────────────────────────────────────────────
def parse_ssulbox(text: str, today) -> list[dict]:
    out = []
    try:
        doc = LH.fromstring(text)
    except Exception:
        return out
    for c in doc.xpath('//article[contains(@class,"ev-card")]'):
        a = c.xpath('.//h3[contains(@class,"ev-card__title")]/a')
        title = clean(a[0].text_content()) if a else ""
        link = a[0].get("href") if a else ""
        host_el = c.xpath('.//span[contains(@class,"ev-host")]')
        host = clean(host_el[0].text_content()) if host_el else ""
        meta = {}
        for div in c.xpath('.//dl[contains(@class,"ev-card__meta")]/div'):
            dts, dds = div.xpath("./dt"), div.xpath("./dd")
            if dts and dds:
                meta[clean(dts[0].text_content())] = clean(dds[0].text_content())
        facts = {}
        for div in c.xpath('.//dl[contains(@class,"ev-guide__facts")]/div'):
            dts, dds = div.xpath("./dt"), div.xpath("./dd")
            if dts and dds:
                facts[clean(dts[0].text_content())] = clean(dds[0].text_content())
        steps = [clean(x.text_content()) for x in c.xpath('.//ol[contains(@class,"ev-guide__steps")]/li')]
        notes_l = [clean(x.text_content()) for x in c.xpath('.//ul[contains(@class,"ev-guide__notes")]/li')]
        tags = [clean(x.text_content()) for x in c.xpath('.//span[contains(@class,"ev-tag")]')]
        ef = []
        if str(c.get("data-login")) == "1":
            ef.append("login")
        out.append(C(
            org=host, title=title, prize=meta.get("경품", ""),
            winners=str(c.get("data-winners") or ""),
            deadline=parse_date((c.get("data-deadline") or "")[:10], today),
            announce=parse_date(facts.get("발표", ""), today),
            how=" → ".join(steps) or facts.get("준비물", ""),
            url=link, channel=" ".join(tags),
            note=clean(f"발표: {facts.get('발표', '')} | 입력: {facts.get('입력 정보', '')} | 주의: {' ; '.join(notes_l)[:200]}"),
            steps=steps, extra_flags=ef,
            media_hint=None,
        ))
    return out


# ──────────────────────────────────────────────────────────────
# 14) 리워드랭크 API
# ──────────────────────────────────────────────────────────────
def parse_rewardrank(text: str, today) -> list[dict]:
    """(참고용) 리워드랭크 공개 API 파서 — 2026-12-26 robots.txt 가 /api/ 를 Disallow 하므로 사용 안 함."""
    d = json.loads(text)
    items = d.get("events", []) if isinstance(d, dict) else d
    out = []
    for e in items or []:
        out.append(C(
            org=e.get("host") or "", title=e.get("title") or "",
            prize=e.get("prize") or "", winners="",
            deadline=parse_date(e.get("end") or "", today),
            announce=parse_date(e.get("announce") or "", today),
            how=e.get("how") or "",
            url=e.get("url") or e.get("source") or "",
            channel=clean(e.get("kind")),
            note=clean(f"who={e.get('who') or ''} payout={e.get('payout') or ''} "
                       f"sourceName={e.get('sourceName') or ''} active={e.get('active')}"),
        ))
    return out


def parse_rewardrank_html(text: str, today) -> list[dict]:
    """리워드랭크 /events HTML — robots Allow. JSON-LD ItemList(제목·상세링크)만 수집."""
    out = []
    for it in _jsonld_itemlist(text):
        out.append(C(
            org="", title=clean(it.get("name") or ""), prize="", winners="",
            deadline="", how="", url=clean(it.get("url") or ""),
            channel="", note="리워드랭크 집계(JSON-LD 요약) — 원문 확인 필요",
        ))
    return out


# ──────────────────────────────────────────────────────────────
# 15) 오늘의 줍줍 (jupda.com) — 인라인 JSON entries
# ──────────────────────────────────────────────────────────────
def parse_jupda(text: str, today) -> list[dict]:
    out = []
    jd = None
    for m in re.finditer(r"<script[^>]*>(.*?)</script>", text, re.S):
        b = m.group(1).strip()
        if b.startswith('{"entries"'):
            try:
                jd = json.loads(b)
            except Exception:
                pass
            break
    ef_map = {"portal": "login", "auth": "login"}
    for e in (jd or {}).get("entries", []):
        ef = []
        if e.get("hurdle") in ef_map:
            ef.append(ef_map[e["hurdle"]])
        out.append(C(
            org=e.get("org") or "", title=e.get("title") or "",
            prize=e.get("rewardText") or "", winners=str(e.get("winnerCount") or ""),
            deadline=parse_date(e.get("deadline") or "", today),
            how=clean(f"{e.get('keyword') or ''} | {e.get('hurdle') or ''} | {e.get('authReason') or ''}"),
            url=e.get("link") or "",
            channel=clean(e.get("source") or e.get("category")),
            note=clean(f"hurdle={e.get('hurdle') or ''} directForm={e.get('directForm')} "
                       f"isCommunity={e.get('isCommunity')}"),
            extra_flags=ef,
        ))
    return out


# ──────────────────────────────────────────────────────────────
# 16) 응모천국 유튜브 (eungcheon.com/youtube-events) — JSON-LD ItemList
# ──────────────────────────────────────────────────────────────
def _jsonld_itemlist(text: str) -> list[dict]:
    items = []
    for m in re.finditer(r'<script[^>]*application/ld\+json[^>]*>(.*?)</script>', text, re.S):
        try:
            d = json.loads(m.group(1))
        except Exception:
            continue
        objs = []
        if isinstance(d, dict):
            if "@graph" in d and isinstance(d["@graph"], list):
                objs.extend(d["@graph"])
            objs.append(d)
        elif isinstance(d, list):
            objs.extend(d)
        for o in objs:
            if isinstance(o, dict) and o.get("@type") == "ItemList":
                items.extend(o.get("itemListElement") or [])
    return items


def parse_eungcheon(text: str, today) -> list[dict]:
    out = []
    for it in _jsonld_itemlist(text):
        url = it.get("url") or ""
        name = clean(it.get("name") or "")
        out.append(C(
            org="", title=name, prize="", winners="",
            deadline="", how="유튜브 구독·좋아요·댓글 이벤트",
            url=url, channel="유튜브", media_hint="유튜브이벤트",
            note="응모천국 집계(요약 카드) — 원문 확인 필요",
        ))
    return out


def parse_eventmoa(text: str, today) -> list[dict]:
    out = []
    for it in _jsonld_itemlist(text):
        url = it.get("url") or ""
        name = clean(it.get("name") or "")
        out.append(C(
            org="", title=name, prize="", winners="",
            deadline="", how="유튜브 구독·좋아요·댓글 이벤트",
            url=url, channel="유튜브", media_hint="유튜브이벤트",
            note="이벤트모아 집계(요약 카드) — 원문 확인 필요",
        ))
    return out


# ──────────────────────────────────────────────────────────────
# 18) 유튜브 — 키워드 검색 HTML · 채널 RSS · 채널 게시물(posts) HTML
#     0토큰 HTTP 파싱: ytInitialData(JSON) / Atom XML 만 읽는다.
#     필터: 제목에 이벤트 키워드(common.youtube_event_reason) — 무관 키워드는 제외,
#           제목에 없으면 설명·본문 앞부분의 강한 이벤트 문구(common.youtube_desc_event)만 허용.
# ──────────────────────────────────────────────────────────────
_YT_HOW_VIDEO = "유튜브 영상 이벤트 — 설명란·고정댓글 확인"
_YT_HOW_POST = "유튜브 채널 게시물 이벤트 — 게시물 댓글 확인"


def _yt_initial_data(text: str):
    key = "var ytInitialData = "
    i = (text or "").find(key)
    if i < 0:
        return None
    try:
        obj, _ = json.JSONDecoder().raw_decode(text, i + len(key))
    except Exception:
        return None
    return obj if isinstance(obj, dict) else None


def _yt_walk(obj, key: str) -> list:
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


def _yt_runs(o) -> str:
    if isinstance(o, dict):
        if "runs" in o:
            return "".join(str(r.get("text", "")) for r in (o.get("runs") or []))
        return str(o.get("simpleText") or "")
    return str(o or "")


def _yt_decode_handle(cb: str) -> str:
    cb = str(cb or "").strip()
    if not cb:
        return ""
    if cb.startswith("http"):
        cb = "/" + cb.split("://", 1)[1].split("/", 1)[1] if "/" in cb.split("://", 1)[1] else ""
    if cb.startswith("/"):
        cb = cb[1:]
    if cb.startswith("@"):
        return "@" + urllib.parse.unquote(cb[1:])
    return cb


_YT_REWARD_WORDS = (
    "키보드", "키캡", "스위치", "마우스", "모니터", "스피커", "이어폰", "헤드폰", "헤드셋", "노트북", "태블릿",
    "아이패드", "갤럭시", "에어팟", "스마트워치", "충전기", "보조배터리", "거치대", "마이크", "조명", "장패드",
    "데스크매트", "공구함", "공구", "드릴", "임팩", "드라이버", "렌치", "멀티탭", "청소기", "가습기", "제습기",
    "커피", "아메리카노", "라떼", "기프티콘", "기프트카드", "상품권", "네이버페이", "포인트", "쿠폰", "교환권",
    "금액권", "이용권", "관람권", "티켓", "굿즈", "텀블러", "마사지기", "향수", "도서", "식품", "간식", "쿠키",
    "케이크", "치킨", "피자", "버거", "아이스크림", "원권", "세트",
)
_YT_PRIZE_STOP = ("이벤트", "댓글", "구독", "좋아요", "팔로우", "참여", "추첨", "영상", "채널", "오늘", "이번",
                  "지금", "함께", "여러분", "기간", "마감", "안내")
_YT_PRIZE_PAT3 = re.compile(r"(?:증정|드림|giveaway)\s*[:：]\s*([^\n|/·]{2,36})", re.I)
_YT_PRIZE_PAT2 = re.compile(r"([가-힣A-Za-z0-9()&+.\-\s]{2,28}?)\s*(?:증정|드려요|드립니다|드림|제공|나눔|선물)")
_YT_PRIZE_PAT1 = re.compile(r"(?:경품|상품|선물|기프티콘|상품권|혜택)\s*(?:으로|을|를|은|는)?\s*[:：]?\s*([^\n|/·]{2,36})")
_YT_AMOUNT_RE = re.compile(r"\d[\d,.]*\s*(?:만|천)?\s*원")
_YT_BAD_TAIL_RE = re.compile(r"(?:니다|합니다|드립니다|해요|세요|어요|겠습니다|었습니다|았습니다|습니다)$")
_YT_PRIZE_BAD_WORDS = ("이벤트", "나눔", "댓글", "구독", "좋아요", "참여", "추첨", "무료", "오늘", "이번", "지금",
                       "여러분", "기념", "프로모션", "할인", "행사", "공지", "안내", "마감", "기간", "당첨")


def _yt_tidy(s: str) -> str:
    s = re.sub(r"^[\-–—:·•\s]+|[\-–—:·•\s]+$", "", clean(s or ""))
    s = re.sub(r"(\s*[!~])+$", "", s)
    return s[:60].strip()


def _yt_prize_ok(s: str) -> bool:
    s = (s or "").strip()
    if not (2 <= len(s) <= 40):
        return False
    if _YT_BAD_TAIL_RE.search(s):
        return False
    return bool(_YT_AMOUNT_RE.search(s) or any(w in s for w in _YT_REWARD_WORDS))


def _yt_prize_clean(g: str) -> str:
    g = _yt_tidy(g)
    for sep in ("!", "?", ".", "…", "—", "|"):
        if sep in g:
            g = g.split(sep)[-1].strip()
    for stop in _YT_PRIZE_STOP:
        if stop in g:
            g = g.split(stop)[-1].strip(" ,·")
    g = " ".join(g.split()[:5])
    return g.strip(" ,·")


def _yt_prize_body(body: str, channel_name: str = "") -> str:
    """경품 추출용 본문 — 채널명·[태그] 를 지워 브랜드명이 경품으로 잡히지 않게 한다."""
    b = clean(body or "")
    b = re.sub(r"\[[^\]]{0,40}\]", " ", b)
    cn = clean(channel_name or "")
    if cn:
        for tok in {cn, cn.replace(" ", "")}:
            if tok and len(tok) >= 2:
                b = b.replace(tok, " ")
    return re.sub(r"\s+", " ", b).strip()


def yt_extract_prize(text: str) -> str:
    """설명·제목·게시물 본문에서 경품 문구를 추정 추출(휴리스틱, 추정값)."""
    t = clean(text or "")
    if not t:
        return ""
    for rx in (_YT_PRIZE_PAT3, _YT_PRIZE_PAT2, _YT_PRIZE_PAT1):
        for m in rx.finditer(t):
            g = _yt_prize_clean(m.group(1))
            if _yt_prize_ok(g):
                return g[:40]
    # 보상 단어 주변 창(window) — 앞 토큰(브랜드·모델명)과 개수 표현을 함께
    for w in _YT_REWARD_WORDS:
        for i in [k for k in range(len(t)) if t.startswith(w, k)][:3]:
            start = t.rfind(" ", 0, max(0, i)) + 1 if i > 0 else 0
            prev_start = t.rfind(" ", 0, max(0, start - 1)) + 1 if start > 0 else 0
            prev = t[prev_start:start].strip(" [](){}·,·\"'")
            end = i + len(w)
            m = re.match(r"[가-힣A-Za-z0-9+\-]*", t[end:])
            if m:
                end += m.end()
            m2 = re.match(r"\s*\d+\s*(?:종|개|명|세트|박스|장|병|잔|개입)", t[end:])
            if m2:
                end += m2.end()
            base = t[start:end].strip(" [](){}·,·\"'")
            if (prev and 1 <= len(prev) <= 12 and re.search(r"[가-힣A-Za-z0-9]", prev)
                    and not any(b in prev for b in _YT_PRIZE_BAD_WORDS) and not re.search(r"[다요]$", prev)):
                base = prev + " " + base
            base = _yt_tidy(base)
            if _yt_prize_ok(base):
                return base[:40]
    return ""


_YT_DATE_TOK = r"(?:\d{4}\s*[.\-/]\s*\d{1,2}\s*[.\-/]\s*\d{1,2}|\d{1,2}\s*[월/.]\s*\d{1,2}\s*일?)"
# 기간 범위 구분자 — '~', '부터 ... 까지', '-'(양옆 공백 또는 날짜끝-날짜시작)
_YT_RANGE_SEP = r"(?:~|∼|〜|–|—|-|부터)\s*(?:까지\s*)?"
# 기간 문맥이 붙은 범위: '이벤트 기간: 12/20 ~ 12/31', '응모기간 2026.12.20-2026.12.31'
_YT_RANGE_CTX_RE = re.compile(
    r"(?:이벤트\s*기간|응모\s*기간|행사\s*기간|접수\s*기간|이벤트\s*종료|마감일?|종료|까지|기간)"
    r"\s*[:：]?\s*(?:~|-|–)?\s*(" + _YT_DATE_TOK + r")\s*" + _YT_RANGE_SEP + r"(" + _YT_DATE_TOK + r")")
# 문맥 없이도 날짜 두 개가 범위로 이어진 경우: '12/20 ~ 12/31', '12월 20일부터 12월 31일까지'
_YT_RANGE_RE = re.compile(
    r"(" + _YT_DATE_TOK + r")\s*" + _YT_RANGE_SEP + r"(" + _YT_DATE_TOK + r")")
_YT_DATE_CTX_RE = re.compile(
    r"(?:마감|종료|까지|마감일|마감일자|이벤트\s*기간|이벤트\s*종료)\s*[:：]?\s*(?:~|-|–)?\s*"
    r"(" + _YT_DATE_TOK + r")")
_YT_CUTOFF_WORD_RE = re.compile(r"(?:마감|종료|까지)\s*[:：]?\s*~?\s*(\d{1,2}\s*[월/.]\s*\d{1,2})")
_YT_TILDE_DATE_RE = re.compile(r"~\s*(" + _YT_DATE_TOK + r")")
# 마감·참여기간이 아닌 '이행 기간' 문맥(배송·발송·지급·이행 등) — 이런 범위는 마감일로 쓰지 않는다
_YT_FULFILL_RE = re.compile(
    r"배송(?!\s*비)|발송|출고|배달|지급|이행|수령|교환\s*(?:기간|처)|"
    r"사용\s*(?:기간|기한)|이용\s*(?:기간|기한)|유효\s*(?:기간|기한)|유효기간|"
    r"당첨자?\s*발표|발표\s*일|심사|정산|입금")
# 범위 바로 뒤에 붙는 이행 문맥: '1/5 - 1/10 발송', '1/5~1/10까지 배송' (사이에 명사가 끼면 보지 않는다)
_YT_FULFILL_SUFFIX_RE = re.compile(
    r"^\s*(?:까지\s*)?(?:부터\s*)?(?:사이\s*)?(?:중\s*)?(?:에\s*)?(?:배송|발송|출고|배달|지급|이행|수령)")
# '배송 마감: 1/5' 처럼 키워드 바로 앞에 이행 단어가 붙은 경우만 이행 마감으로 본다
_YT_FULFILL_QUALIFIER_RE = re.compile(
    r"(?:배송|발송|출고|배달|지급|이행|수령|교환|반품|당첨자?\s*발표|발표|심사|정산|입금)\s*$")
# 그 자체로 참여기간임을 밝히는 표지(이행 문맥 검사 없이 인정)
_YT_STRONG_PERIOD_RE = re.compile(r"^(?:이벤트\s*기간|응모\s*기간|행사\s*기간|접수\s*기간|이벤트\s*종료)")
_YT_CLAUSE_SPLIT_RE = re.compile(r"[\n;·|(\[]|\s/\s|[.!?]\s|,\s")
_YT_FULL_DATE_RE = re.compile(r"(20\d{2})\s*[.\-/]\s*(\d{1,2})\s*[.\-/]\s*(\d{1,2})")
_YT_MD_TOKEN_RE = re.compile(r"(?<!\d)(\d{1,2})\s*[월/.]\s*(\d{1,2})")


def _yt_fulfillment_before(t: str, start: int, window: int = 24) -> bool:
    """범위·날짜 앞 같은 절 안(window 글자)에 배송·발송·지급·이행 같은 이행 문맥이 있는지."""
    pre = t[max(0, start - window):start]
    pre = _YT_CLAUSE_SPLIT_RE.split(pre)[-1]
    return bool(_YT_FULFILL_RE.search(pre))


def _yt_range_post_is_fulfillment(t: str, end: int) -> bool:
    """범위 바로 뒤 같은 절 안에 이행(배송·발송·지급·이행) 문맥이 붙는지."""
    post = _YT_CLAUSE_SPLIT_RE.split(t[end:end + 16])[0]
    return bool(post) and bool(_YT_FULFILL_SUFFIX_RE.search(post) or _YT_FULFILL_RE.search(post))


def _yt_range_end_date(start_tok: str, end_tok: str, today=None) -> str:
    """범위의 끝 날짜를 반환(연도 상속 포함).

    시작날짜에 연도가 명시되고 끝날짜가 연도 생략형이면 시작 연도를 상속한다
    — 예: '2026.12.20 ~ 12.31' → 2026-12-31, '2026.12.20 ~ 1.5' → 2027-01-05(연말→연초 +1년).
    끝날짜에 연도가 명시돼 있으면 그 연도를 그대로 쓴다.
    """
    today = today or cm.today_kst()
    if _YT_FULL_DATE_RE.search(end_tok):
        return parse_date(end_tok, today)
    sf = _YT_FULL_DATE_RE.search(start_tok)
    em = _YT_MD_TOKEN_RE.search(end_tok)
    if sf and em:
        sy, smon, sday = int(sf.group(1)), int(sf.group(2)), int(sf.group(3))
        emon, eday = int(em.group(1)), int(em.group(2))
        ey = sy + (1 if (emon, eday) < (smon, sday) else 0)
        try:
            return datetime.date(ey, emon, eday).isoformat()
        except ValueError:
            return ""
    return parse_date(end_tok, today)


def yt_extract_deadline(text: str, today=None) -> str:
    """마감 문맥(기간 범위·마감·종료·까지·~)이 붙은 날짜만 마감일로 추출(추정값, 없으면 '').

    * '이벤트 기간: 12/20 ~ 12/31' 같은 참여기간 범위는 시작일이 아니라 종료일(12/31)을 반환한다.
    * 명시 마감 키워드(마감: 12/31)와 참여기간 범위를 우선하고, 배송·발송·지급·이행 기간 문맥은 제외한다.
    * 범위 끝날짜가 연도 생략형이면 시작날짜의 연도를 상속한다('2026.12.20 ~ 12.31' → 2026-12-31).
    """
    t = clean(text or "")
    if not t:
        return ""
    # 1) 참여기간 문맥이 붙은 범위 → 종료일(group 2). '배송 기간' 처럼 바로 앞이 이행 문맥이면 건너뛴다.
    for m in _YT_RANGE_CTX_RE.finditer(t):
        if not _YT_STRONG_PERIOD_RE.match(m.group(0)) and \
                _YT_FULFILL_QUALIFIER_RE.search(t[max(0, m.start() - 12):m.start()]):
            continue
        d = _yt_range_end_date(m.group(1), m.group(2), today)
        if d:
            return d
    # 2) 명시 마감 키워드 + 단일 날짜 (마감: 12/31, 종료 12/31) — 문맥 없는 범위보다 우선
    for rx in (_YT_DATE_CTX_RE, _YT_CUTOFF_WORD_RE):
        for m in rx.finditer(t):
            if _YT_FULFILL_QUALIFIER_RE.search(t[max(0, m.start() - 8):m.start()]):
                continue
            d = parse_date(m.group(1), today)
            if d:
                return d
    # 3) 문맥 없는 범위('12/20 ~ 12/31') — 앞·뒤가 배송·발송·지급·이행 문맥이면 제외
    for m in _YT_RANGE_RE.finditer(t):
        if _yt_fulfillment_before(t, m.start()) or _yt_range_post_is_fulfillment(t, m.end()):
            continue
        d = _yt_range_end_date(m.group(1), m.group(2), today)
        if d:
            return d
    # 4) '~1/2 까지' 같은 단일 날짜 문맥
    for m in _YT_TILDE_DATE_RE.finditer(t):
        if _yt_fulfillment_before(t, m.start()) or _yt_range_post_is_fulfillment(t, m.end()):
            continue
        d = parse_date(m.group(1), today)
        if d:
            return d
    return ""


_YT_REL_RE = re.compile(r"(\d+)\s*(분|시간|일|주|개월|년)\s*전")


def yt_relative_days(s: str):
    t = str(s or "")
    if "방금" in t or "초 전" in t:
        return 0
    if "어제" in t:
        return 1
    m = _YT_REL_RE.search(t)
    if not m:
        return None
    n = int(m.group(1))
    return n * {"분": 0, "시간": 0, "일": 1, "주": 7, "개월": 30, "년": 365}[m.group(2)]


def _yt_search_entries(text: str, today, query: str = ""):
    """검색 결과 HTML → [(후보 dict, 채널 dict)] — 이벤트 필터 통과 영상만."""
    data = _yt_initial_data(text)
    if not data:
        return []
    out = []
    for v in _yt_walk(data, "videoRenderer"):
        if not isinstance(v, dict):
            continue
        vid = str(v.get("videoId") or "")
        if len(vid) != 11:
            continue
        title = clean(_yt_runs(v.get("title")))
        if not title:
            continue
        snip = clean(" ".join(_yt_runs(s.get("snippetText")) for s in (v.get("detailedMetadataSnippets") or [])))
        # 제목 기준 필터(브리프): 제목에 이벤트 키워드가 있고 무관 키워드·판매프로모션이 없을 때만
        if cm.youtube_event_reason(title) is not None:
            continue
        by = ((v.get("longBylineText") or v.get("ownerText") or {}).get("runs") or [{}])[0]
        ch_name = clean(by.get("text") or "")
        if cm.YT_NEWS_CHANNEL_RE.search(ch_name):  # 언론사·뉴스 채널 제외
            continue
        be = (by.get("navigationEndpoint") or {}).get("browseEndpoint") or {}
        ch = {"channel_id": str(be.get("browseId") or ""),
              "handle": _yt_decode_handle(be.get("canonicalBaseUrl") or ""), "name": ch_name}
        pub = clean(_yt_runs(v.get("publishedTimeText")))
        body = f"{title} {snip}"
        cand = C(org=ch_name, title=title, prize=yt_extract_prize(_yt_prize_body(body, ch_name)),
                 deadline=yt_extract_deadline(body, today), how=_YT_HOW_VIDEO,
                 url=f"https://www.youtube.com/watch?v={vid}", channel="유튜브", media_hint="유튜브이벤트",
                 note=clean(f"검색:{query} · 게시:{pub} · {snip[:140]}"))
        out.append((cand, ch))
    return out


def parse_youtube_search(text: str, today, query: str = "") -> list[dict]:
    return [c for c, _ in _yt_search_entries(text, today, query)]


def youtube_search_channels(text: str, today, query: str = "") -> list[dict]:
    """검색 결과 HTML 중 '이벤트 필터를 통과한 영상'의 채널 정보(와치리스트 자동 누적용)."""
    return [ch for _, ch in _yt_search_entries(text, today, query)]


_YT_STAGE_LABEL = {"desc": "설명란", "comment": "고정댓글", "caption": "자동자막"}
_YT_STAGE_HOW = {
    "desc": "유튜브 영상 이벤트 — 설명란 확인",
    "comment": "유튜브 영상 이벤트 — 고정댓글 확인",
    "caption": "유튜브 영상 이벤트 — 자막 확인",
}


def youtube_rss_items(text: str, today, channel_name: str = "", channel_id: str = "") -> list[dict]:
    """채널 RSS(최신 15개 업로드) 전체 엔트리 — 1단(제목)·2단(설명란)·3단(고정댓글·자막) 스캔 공용.

    각 항목: video_id, title, published(YYYY-MM-DD), published_date, description(공백 정리),
             lines(설명란 원문 줄 목록 — 줄 단위 매칭용), url, channel_name, channel_id
    최근 60일을 넘긴 영상은 버린다(채널 RSS 는 최신 15개라 오래된 영상이 섞여 들어온다).
    """
    import xml.etree.ElementTree as ET
    try:
        root = ET.fromstring(text)
    except Exception:
        return []
    ns = {"a": "http://www.w3.org/2005/Atom", "yt": "http://www.youtube.com/xml/schemas/2015",
          "media": "http://search.yahoo.com/mrss/"}
    feed_title = clean(root.findtext("a:title", "", ns) or "")
    cname = clean(channel_name) or feed_title
    out = []
    for e in root.findall("a:entry", ns):
        vid = (e.findtext("yt:videoId", "", ns) or "").strip()
        title = clean(e.findtext("a:title", "", ns) or "")
        if not vid or not title:
            continue
        published = clean((e.findtext("a:published", "", ns) or "")[:10])
        pub_d = None
        try:
            pub_d = datetime.date.fromisoformat(published) if published else None
            if pub_d and (today - pub_d).days > 60:
                continue
        except Exception:
            pass
        raw_desc = e.findtext("media:group/media:description", "", ns) or ""
        lines = [" ".join(x.split()) for x in html.unescape(raw_desc).replace("\r", "\n").split("\n")]
        lines = [x for x in lines if x]
        desc = clean(" ".join(lines))
        out.append({"video_id": vid, "title": title, "published": published, "published_date": pub_d,
                    "description": desc, "lines": lines,
                    "url": f"https://www.youtube.com/watch?v={vid}",
                    "channel_name": cname, "channel_id": channel_id})
    return out


def youtube_video_candidate(item: dict, today, stage: str = "title", snippet: str = "") -> dict:
    """RSS 항목 1개 → 이벤트 후보 dict. stage=title 이면 기존 1단(제목) 동작 그대로.

    숨은 이벤트(desc/comment/caption)는 매칭 조각(snippet)을 본문으로 써서 경품·마감을 추출한다
    (설명란 전체를 넣으면 '공구왕' 같은 브랜드명이 경품으로 오추출되기 때문).
    """
    cname = item["channel_name"]
    title = item["title"]
    desc = item["description"]
    if stage == "title":
        body = f"{title} {desc[:600]}"
        return C(
            org=cname, title=title, prize=yt_extract_prize(_yt_prize_body(body, cname)),
            deadline=yt_extract_deadline(body, today), how=_YT_HOW_VIDEO,
            url=item["url"], channel="유튜브", media_hint="유튜브이벤트",
            note=clean(f"채널 RSS · 게시:{item['published']}"),
            # 설명란의 참여 조건(구매 후 인증 필수·회원가입 등)을 플래그로 보존 — 본문은 note 로 넘어가지 않는다
            extra_flags=cm.detect_flags(f"{title} {desc}"),
        )
    snip = clean(snippet or "")
    label = _YT_STAGE_LABEL.get(stage, stage)
    # 마감일은 매칭된 이벤트 증거(고정댓글·자막 조각)에서 먼저, 없을 때만 설명란으로 폴백
    # (설명란의 다른 프로모션 기간이 이벤트 마감을 덮어쓰지 않게)
    dl = yt_extract_deadline(snip, today) or yt_extract_deadline(f"{title} {desc[:600]} {snip}", today)
    return C(
        org=cname, title=title,
        prize=yt_extract_prize(_yt_prize_body(snip, cname)),
        deadline=dl,
        how=_YT_STAGE_HOW.get(stage, _YT_HOW_VIDEO),
        url=item["url"], channel="유튜브", media_hint="유튜브이벤트",
        note=clean(f"채널 RSS · 게시:{item['published']} · {label} 매칭"),
        # 참여 조건 플래그(구매 인증·회원가입 등)는 설명란 전체에서도 잡는다(매칭 조각에 없을 수 있음)
        extra_flags=cm.detect_flags(f"{title} {desc} {snip}"),
    )


def parse_youtube_rss(text: str, today, channel_name: str = "", channel_id: str = "") -> list[dict]:
    """채널 RSS(최신 15개 업로드) — 제목(또는 설명 앞부분)에 이벤트 문구가 있는 영상만."""
    out = []
    for it in youtube_rss_items(text, today, channel_name, channel_id):
        if cm.youtube_event_reason(it["title"]) is not None:
            continue
        out.append(youtube_video_candidate(it, today, "title"))
    return out


def _yt_script_json(text: str, key: str):
    """페이지 HTML 에 박힌 var ytInitialData / ytInitialPlayerResponse JSON 블록 추출."""
    t = text or ""
    start = 0
    while True:
        i = t.find(key, start)
        if i < 0:
            return None
        j = t.find("{", i + len(key))
        between = t[i + len(key):j] if j >= 0 else ""
        # 키와 '{' 사이에 JSON 할당이 아닌 문자가 끼면(예: 설정 키 목록) 다음 출현으로 넘어간다
        if j >= 0 and len(between) <= 4 and ";" not in between and "\n" not in between:
            try:
                obj, _ = json.JSONDecoder().raw_decode(t, j)
                if isinstance(obj, dict):
                    return obj
            except Exception:
                pass
        start = i + len(key)


def youtube_watch_meta(text: str) -> dict:
    """시청 페이지 HTML 1회로 3단 스캔용 정보만 뽑는다(0토큰).

    · comments_token : 고정댓글 조회용 InnerTube continuation 토큰(ytInitialData)
    · api_key / client_version : /youtubei/v1/next POST 에 필요
    · caption_url : 한국어 자막(자동생성 우선) timedtext baseUrl(ytInitialPlayerResponse)
    """
    t = text or ""
    out = {"comments_token": "", "api_key": "", "client_version": "", "caption_url": ""}
    m = re.search(r'"INNERTUBE_API_KEY"\s*:\s*"([^"]+)"', t)
    if m:
        out["api_key"] = m.group(1)
    m = re.search(r'"INNERTUBE_CLIENT_VERSION"\s*:\s*"([^"]+)"', t)
    if m:
        out["client_version"] = m.group(1)
    data = _yt_script_json(t, "ytInitialData")
    if isinstance(data, dict):
        for panel in data.get("engagementPanels") or []:
            p = (panel or {}).get("engagementPanelSectionListRenderer") or {}
            if p.get("panelIdentifier") != "engagement-panel-comments-section":
                continue
            try:
                tok = (p["content"]["sectionListRenderer"]["contents"][0]["itemSectionRenderer"]
                       ["contents"][0]["continuationItemRenderer"]["continuationEndpoint"]
                       ["continuationCommand"]["token"])
            except Exception:
                tok = ""
            if tok:
                out["comments_token"] = str(tok)
                break
        if not out["comments_token"]:
            # 패널 구조가 달라도 '댓글 섹션'(sectionIdentifier=comment-item-section) 안의 토큰만 잡는다.
            # (연관 동영상 continuation 도 WATCH_NEXT 라서 첫 토큰을 그대로 쓰면 댓글이 아니다)
            for sec in _yt_walk(data, "itemSectionRenderer"):
                if not isinstance(sec, dict) or sec.get("sectionIdentifier") != "comment-item-section":
                    continue
                for c in _yt_walk(sec, "continuationCommand"):
                    if (isinstance(c, dict) and c.get("token")
                            and c.get("request") == "CONTINUATION_REQUEST_TYPE_WATCH_NEXT"):
                        out["comments_token"] = str(c["token"])
                        break
                if out["comments_token"]:
                    break
    pr = _yt_script_json(t, "ytInitialPlayerResponse")
    if isinstance(pr, dict):
        tracks = (((pr.get("captions") or {}).get("playerCaptionsTracklistRenderer") or {})
                  .get("captionTracks") or [])
        ko_asr = ko_any = None
        for tr in tracks:
            if not isinstance(tr, dict) or tr.get("languageCode") != "ko":
                continue
            if tr.get("kind") == "asr" and ko_asr is None:
                ko_asr = tr
            elif ko_any is None:
                ko_any = tr
        pick = ko_asr or ko_any
        if pick and pick.get("baseUrl"):
            out["caption_url"] = str(pick["baseUrl"])
    return out


def _yt_multiline(s: str) -> str:
    """줄바꿈은 유지하고 각 줄의 공백만 정리 — 줄 단위 이벤트 매칭(고정댓글)용."""
    return "\n".join(" ".join(ln.split()) for ln in str(s or "").replace("\r", "\n").split("\n")
                     if ln.strip())


def youtube_pinned_comment(data) -> str:
    """InnerTube /youtubei/v1/next (댓글 continuation) 응답에서 고정댓글 본문만 추출."""
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except Exception:
            return ""
    if not isinstance(data, dict):
        return ""
    ents = {}
    for m in ((data.get("frameworkUpdates") or {}).get("entityBatchUpdate") or {}).get("mutations") or []:
        p = (m or {}).get("payload") or {}
        if isinstance(p, dict) and "commentEntityPayload" in p:
            ents[m.get("entityKey")] = p["commentEntityPayload"]
    pinned_vms = []
    for ep in data.get("onResponseReceivedEndpoints") or []:
        items = (((ep or {}).get("reloadContinuationItemsCommand") or {}).get("continuationItems")
                 or ((ep or {}).get("appendContinuationItemsAction") or {}).get("continuationItems")
                 or [])
        for it in items:
            if not isinstance(it, dict):
                continue
            ctr = it.get("commentThreadRenderer") or {}
            if not isinstance(ctr, dict):
                continue
            # 구형 구조: comment.commentRenderer + pinnedCommentBadge
            cr = (ctr.get("comment") or {}).get("commentRenderer") or {}
            if isinstance(cr, dict) and cr.get("pinnedCommentBadge"):
                txt = _yt_multiline(_yt_runs(cr.get("contentText")))
                if txt:
                    return txt
            vm = ((ctr.get("commentViewModel") or {}).get("commentViewModel") or {})
            if not isinstance(vm, dict) or not vm:
                continue
            if vm.get("pinnedText") or vm.get("renderingPriority") == "RENDERING_PRIORITY_PINNED_COMMENT":
                pinned_vms.append(vm)
    for vm in pinned_vms:
        key = str(vm.get("commentKey") or vm.get("commentId") or "")
        pe = ents.get(key)
        if isinstance(pe, dict):
            t = (((pe.get("properties") or {}).get("content") or {}).get("content") or "")
            if t:
                return _yt_multiline(t)
    return ""


def youtube_caption_text(body: str) -> str:
    """timedtext 응답(기본 XML 또는 fmt=json3)에서 자막 텍스트만 이어 붙인다."""
    t = (body or "").strip()
    if not t:
        return ""
    if t.startswith("{"):
        try:
            d = json.loads(t)
            segs = []
            for ev in d.get("events") or []:
                for s in ev.get("segs") or []:
                    u = s.get("utf8") or ""
                    if u and u.strip():
                        segs.append(u)
            return clean(" ".join(segs))
        except Exception:
            pass
    out = []
    for m in re.finditer(r"<text[^>]*>(.*?)</text>", t, re.S):
        out.append(html.unescape(re.sub(r"<[^>]+>", " ", m.group(1))))
    return clean(" ".join(out))


def parse_youtube_posts(text: str, today, channel_name: str = "", channel_id: str = "") -> list[dict]:
    """채널 게시물(/posts) HTML — 최근 게시물 중 이벤트 문구가 있는 것만."""
    data = _yt_initial_data(text)
    if not data:
        return []
    cname = clean(channel_name)
    out = []
    for p in _yt_walk(data, "backstagePostRenderer"):
        if not isinstance(p, dict):
            continue
        pid = str(p.get("postId") or "")
        if not pid:
            continue
        raw_body = _yt_runs(p.get("contentText"))
        body = clean(raw_body)
        if len(body) < 8:
            continue
        pub = clean(_yt_runs(p.get("publishedTimeText")))
        age = yt_relative_days(pub)
        if age is not None and age > 60:
            continue
        head = body[:600]
        if cm.YT_WINNER_RE.search(body):  # 당첨자 발표·결과 공개 게시물 제외
            continue
        if cm.YT_NOISE_RE.search(head[:120]) or cm.YT_PROMO_RE.search(head[:120]) and not cm.YT_GIVEAWAY_RE.search(head[:120]):
            continue
        segs = [clean(x) for x in re.split(r"\n+|(?<=[.!?])\s+", raw_body) if clean(x)]
        ev_seg = next((sg for sg in segs if cm.youtube_event_reason(sg) is None), "")
        if not ev_seg:
            continue
        title = ev_seg
        title = (title or body)[:90]
        out.append(C(
            org=cname, title=title, prize=yt_extract_prize(_yt_prize_body(body, cname)),
            deadline=yt_extract_deadline(body, today), how=_YT_HOW_POST,
            url=f"https://www.youtube.com/post/{pid}", channel="유튜브", media_hint="유튜브이벤트",
            note=clean(f"채널 게시물 · {pub}"),
            # 게시물 본문 전체의 참여 조건(유료·구매 인증·회원가입 등)을 플래그로 보존
            extra_flags=cm.detect_flags(body),
        ))
    return out


def youtube_channel_meta(text: str) -> dict:
    """채널 페이지 HTML에서 채널 ID(externalId)·이름·핸들 추출(핸들만 적은 수동 등록 채널 해석용)."""
    t = text or ""
    m = re.search(r'"externalId":"(UC[\w-]{22})"', t)
    if not m:
        return {}
    tm = re.search(r'<meta property="og:title" content="([^"]*)"', t)
    hm = re.search(r'"vanityChannelUrl":"http://www\.youtube\.com/(@[^"]+)"', t)
    return {
        "channel_id": m.group(1),
        "name": html.unescape(tm.group(1)) if tm else "",
        "handle": _yt_decode_handle("/" + hm.group(1)) if hm else "",
    }


# ──────────────────────────────────────────────────────────────
# 19) 이벤트 코리아 (events.kr) — 목록 HTML + 상세 페이지에서 원문 링크 보강
# ──────────────────────────────────────────────────────────────
_KR_ORIG_LINK_RE = re.compile(
    r"(?:youtube\.com|youtu\.be|instagram\.com|form\.naver\.com|docs\.google\.com|forms\.gle|"
    r"blog\.naver\.com|m\.blog\.naver\.com|pf\.kakao\.com|smartstore\.naver\.com)", re.I)


def parse_events_kr(text: str, today) -> list[dict]:
    """events.kr 목록(20건/페이지) — 각 행에서 id·주최·제목·경품·마감(MM/DD) 추출."""
    out = []
    for m in re.finditer(r'<tr[^>]*class="[^"]*event-list-row[^"]*"[^>]*>(.*?)</tr>', text, re.S):
        row = m.group(1)
        idm = re.search(r'event\.php\?id=(\d+)', row)
        if not idm:
            continue
        eid = idm.group(1)
        tm = re.search(r'class="event-title-text"[^>]*title="([^"]*)"', row)
        if not tm:
            tm = re.search(r'class="event-title-text"[^>]*>(.*?)</strong>', row, re.S)
        title = clean(html.unescape(tm.group(1) if tm else ""))
        if not title:
            continue
        hm = re.search(r'class="[^"]*event-host[^"]*">(.*?)</span>', row, re.S)
        host = clean(re.sub(r"<[^>]+>", "", html.unescape(hm.group(1)))).strip("[] ") if hm else ""
        pm = re.search(r'class="prize-tooltip">(.*?)</span>', row, re.S)
        prize = clean(html.unescape(pm.group(1))) if pm else ""
        dm = re.search(r"마감:\s*(\d{1,2})/(\d{1,2})", row)
        deadline = ""
        if dm:
            deadline = parse_date(f"{dm.group(1)}/{dm.group(2)}", today)
        out.append(C(
            org=host, title=title, prize=prize, deadline=deadline,
            how="이벤트 코리아 상세페이지에서 원문 링크 확인", url=f"https://events.kr/event.php?id={eid}",
            media_hint=None, note="집계:이벤트코리아 · 원문 링크 확인 후 갱신",
            detail_id=eid,
        ))
    return out


def parse_events_kr_detail(text: str, today) -> dict:
    """events.kr 상세 페이지 → 원문(official) 링크·마감일·경품 추출."""
    orig = ""
    for m in re.finditer(r'href="(https?://[^"]+)"', text or ""):
        u = html.unescape(m.group(1)).strip()
        if "events.kr" in u or "chatgpt" in u or "claude.ai" in u or "perplexity" in u:
            continue
        if _KR_ORIG_LINK_RE.search(u):
            orig = u
            break
    try:
        body_txt = clean(LH.fromstring(text).text_content())
    except Exception:
        body_txt = clean(re.sub(r"<[^>]+>", " ", text or ""))
    deadline = ""
    m = re.search(r"(?:이벤트\s*기간|응모\s*기간|행사\s*기간)\s*[:：]?\s*[^~]{0,40}~\s*(20\d{2}\s*[.\-/]\s*\d{1,2}\s*[.\-/]\s*\d{1,2})", body_txt)
    if not m:
        m = re.search(r"마감\s*[:：]?\s*(20\d{2}\s*[.\-/]\s*\d{1,2}\s*[.\-/]\s*\d{1,2})", body_txt)
    if m:
        deadline = parse_date(m.group(1), today)
    prize = ""
    pm = re.search(r"경품\s*[:：]\s*([^※✔]{2,80})", body_txt)
    if pm:
        prize = clean(pm.group(1))[:80]
    return {"url": orig, "deadline": deadline, "prize": prize}


# ──────────────────────────────────────────────────────────────
# 20) 혜택마당 (benefitmadang.com/s/event) — JSON-LD ItemList
# ──────────────────────────────────────────────────────────────
def parse_benefitmadang(text: str, today) -> list[dict]:
    out = []
    for it in _jsonld_itemlist(text):
        url = it.get("url") or ""
        name = clean(it.get("name") or "")
        if not name:
            continue
        out.append(C(
            org="", title=name, prize="", deadline="", how="혜택마당 이벤트 목록(집계) — 원문 확인 필요",
            url=url, channel="", media_hint=None, note="혜택마당 집계(요약 카드) — 원문 확인 필요",
        ))
    return out

# ──────────────────────────────────────────────────────────────
# 21) 쌀먹닷컴 경품정보 (ssalmuk.com/community/CATE_community225)
#     목록: rest.ssalmuk.com/api/board/CATE_community225/list (JSON, 38건/페이지)
#     상세: …/detail?code=… (Content-Type: application/json 필요) → 본문 섹션 분해
#     [이벤트 바로가기]=원문 URL · [경품] · [마감] · [당첨 발표] · [참여 방법]
# ──────────────────────────────────────────────────────────────
_SSALMUK_DETAIL_URL = "https://ssalmuk.com/community/CATE_community225/detail?code={code}"
_SSALMUK_SKIP_CATS = {"잡담"}
_SSALMUK_ORG_STOP = {"event", "이벤트", "공지", "필독", "긴급", "알림", "정보"}


def parse_ssalmuk(text: str, today) -> list[dict]:
    """쌀먹닷컴 경품정보 목록 JSON → 후보 리스트.

    * filterName(SNS/댓글 · 퀴즈/설문 · 응모/체험단 · 퀴즈정답 · 앱설치/가입) → channel
    * 제목 끝 (~M/D) → 1차 마감일 (상세의 [마감] 이 오면 그것으로 대체)
    * 제목 앞 [기관] → org, 원문 URL·경품·마감일은 parse_ssalmuk_detail 이 상세로 보강
    """
    try:
        d = json.loads(text)
    except Exception:
        return []
    data = d.get("data") if isinstance(d, dict) else None
    items = data.get("list") if isinstance(data, dict) else None
    out = []
    for it in items or []:
        if not isinstance(it, dict):
            continue
        code = clean(it.get("code") or "")
        subj = clean(it.get("subject") or "")
        if not code or not subj:
            continue
        if clean(it.get("categoryNameKr") or "") in _SSALMUK_SKIP_CATS:
            continue
        tag = clean(it.get("filterName") or "")
        org = ""
        m = re.match(r"^\[([^\[\]]{1,30})\]\s*(.+)$", subj)
        if m and clean(m.group(1)).lower() not in _SSALMUK_ORG_STOP:
            org = clean(m.group(1))
        deadline = ""
        dm = re.search(r"\(\s*[~∼]\s*(\d{1,2})\s*[/.]\s*(\d{1,2})\s*\)\s*$", subj)
        if dm:
            deadline = parse_date(f"{dm.group(1)}/{dm.group(2)}", today)
        out.append(C(
            org=org, title=subj, prize="", deadline=deadline,
            how="", channel=tag or "경품정보",
            url=_SSALMUK_DETAIL_URL.format(code=code),
            note=clean(f"쌀먹닷컴 경품정보 [{tag or '태그없음'}] · 게시 {it.get('registDate') or ''}"),
            media_hint=None, detail_id=code,
        ))
    return out


def _ssalmuk_links(block: str) -> list[str]:
    out = []
    for m in re.finditer(r'href=["\'](https?://[^"\']+)["\']', block or "", re.I):
        u = html.unescape(m.group(1)).strip()
        if u and u not in out:
            out.append(u)
    return out


def _ssalmuk_pick_date(raw: str, today) -> str:
    """'2027.03.11' 또는 '2026.12.20 ~ 2027.1.5' 같은 문자열 → 마감일(범위면 종료일)."""
    t = clean(raw)
    if not t:
        return ""
    fulls = re.findall(r"20\d{2}\s*[./-]\s*\d{1,2}\s*[./-]\s*\d{1,2}", t)
    if fulls:
        return parse_date(fulls[-1], today)
    mds = re.findall(r"(?<!\d)\d{1,2}\s*[/.]\s*\d{1,2}(?!\d)", t)
    if mds:
        return parse_date(mds[-1], today)
    return ""


def parse_ssalmuk_detail(text: str, today) -> dict:
    """쌀먹닷컴 상세 JSON → 원문(이벤트 바로가기) URL·경품·마감일·당첨 발표·참여 방법."""
    try:
        d = json.loads(text)
    except Exception:
        return {}
    data = d.get("data") if isinstance(d, dict) else None
    if not isinstance(data, dict):
        return {}
    body = "\n".join(str(c.get("content") or "") for c in (data.get("contentList") or [])
                     if isinstance(c, dict))
    if not body.strip():
        return {}
    sections: dict[str, str] = {}
    sec_links: dict[str, list[str]] = {}
    cur = ""
    for block in re.split(r"</p\s*>|<br\s*/?>|\n", body, flags=re.I):
        links = _ssalmuk_links(block)
        line = clean(re.sub(r"<[^>]+>", " ", block))
        m = re.match(r"^\[([^\[\]]{1,16})\]\s*(.*)$", line)
        if m:
            cur = clean(m.group(1))
            rest = clean(m.group(2))
            sections.setdefault(cur, "")
            sec_links.setdefault(cur, [])
            if rest:
                sections[cur] = clean(sections[cur] + " " + rest)
        elif cur and line:
            sections[cur] = clean(sections.get(cur, "") + " " + line)
        if cur and links:
            for u in links:
                if u not in sec_links.setdefault(cur, []):
                    sec_links[cur].append(u)

    def _sec(*names):
        for name in names:
            for k, v in sections.items():
                if name in k:
                    return v
        return ""

    # 원문 URL: [이벤트 바로가기] 링크 우선 → 그 밖의 섹션 링크 → 본문 전체 링크
    ordered: list[str] = []
    for k, ls in sec_links.items():
        if any(w in k for w in ("바로가기", "링크")):
            ordered.extend(ls)
    for ls in sec_links.values():
        ordered.extend(ls)
    ordered.extend(_ssalmuk_links(body))
    orig = ""
    for u in ordered:
        if cm.official_url_kind(u) is not None:
            orig = u
            break
    prize = _sec("경품")
    deadline = _ssalmuk_pick_date(_sec("마감"), today)
    if not deadline:
        deadline = _ssalmuk_pick_date(_sec("기간"), today)
    announce = _ssalmuk_pick_date(_sec("당첨", "발표"), today)
    how = clean(re.sub(r"https?://\S+", " ", _sec("참여", "방법")))
    return {
        "url": orig,
        "prize": prize[:120],
        "deadline": deadline,
        "announce": announce,
        "how": how[:200],
    }
