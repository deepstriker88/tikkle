# -*- coding: utf-8 -*-
"""소스별 0토큰 파서 — 응답 텍스트(JSON/HTML) → 표준 후보 dict 리스트.

후보 dict 키: org, title, prize, winners, deadline, announce, how, url, note,
             steps(list), channel, extra_flags(list), media_hint(str|None)
"""
from __future__ import annotations

import html
import json
import re
from urllib.parse import urljoin

from lxml import html as LH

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
        out.append(C(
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
