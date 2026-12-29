#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""선택형 텔레그램 알림 — secrets(TELEGRAM_BOT_TOKEN·TELEGRAM_CHAT_ID)가 있을 때만 동작한다.
없으면 조용히 종료(exit 0)하므로 토큰 없이도 GitHub Actions 는 정상 성공한다.
0토큰 수집 결과 중 '티끌모아 레이더'(D-0~D-1·무로그인·무료·기프티콘/IT·공구·데스크) 상위 건만 보낸다.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import requests

HERE = Path(__file__).resolve().parent
RADAR = HERE / "public_site" / "data" / "radar.json"


def main() -> int:
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat:
        print("[skip] telegram secrets not set")
        return 0
    if not RADAR.exists():
        print("[skip] radar.json 없음")
        return 0
    try:
        doc = json.loads(RADAR.read_text(encoding="utf-8"))
    except Exception as e:
        print(f"[skip] radar.json 읽기 실패: {e}")
        return 0
    items = doc.get("items") or []
    if not items:
        print("[skip] radar 신규 없음")
        return 0
    lines = [f"🎯 티끌모아 레이더 — D-0~D-1 고효율 {len(items)}건 (무로그인·무료)"]
    for it in items[:12]:
        d = it.get("d_day")
        tag = "D-0" if d == 0 else f"D-{d}"
        title = (it.get("title") or "")[:46]
        prize = (it.get("prize") or "경품 미표기")[:30]
        comp = it.get("competition") or "경쟁률 비공개"
        lines.append(f"[{tag}] {(it.get('agency') or '')[:14]} · {title} · {prize} · {comp}")
    lines.append("https://deepstriker88.github.io/tikkle/")
    text = "\n".join(lines)[:3900]
    try:
        r = requests.post(f"https://api.telegram.org/bot{token}/sendMessage",
                          data={"chat_id": chat, "text": text, "disable_web_page_preview": "true"},
                          timeout=15)
        print(f"[telegram] {r.status_code}")
    except Exception as e:  # 알림 실패가 수집·배포를 막지 않게 한다
        print(f"[warn] telegram send failed: {type(e).__name__}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
