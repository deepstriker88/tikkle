# tikkle DESIGN.md — UI 원칙 (탈 AI 슬롭)

> 이 문서가 먼저다. `scripts/event_pipeline/build_public_site.py`의 `INDEX_HTML`(단일 HTML+CSS+JS, 외부 CDN 0)을
> 고치기 전에 이 원칙과 아래 "검증으로 고정된 스펙"을 확인한다. 빌드: `python3 scripts/event_pipeline/build_public_site.py`.

## 1. 기본 원칙

1. **4pt 그리드** — 간격·크기는 `4 · 8 · 12 · 16 · 24 · 32`에서 고른다.
   좌우 기준선(rail)은 데스크톱·모바일 모두 **16px** 하나로 맞춘다(헤더·본문·카드 가장자리).
2. **글자 굵기 2종** — 본문 `400`, 강조 `600`. 그 밖의 굵기(500 등)는 쓰지 않는다.
   (탭 활성 `700`은 아래 "고정 스펙" 때문에 유지한다.)
3. **숫자는 `tabular-nums`** — D-Day, 건수, 인원, 경쟁률, 상태 줄 등 숫자가 세로로 정렬되는 곳은
   `font-variant-numeric: tabular-nums`.
4. **색 60/30/10** — 60 중립 바탕(`--bg`) · 30 카드 면(`--surface`) · 10 포인트 **한 색**(`--accent` 청).
   경고는 D-0/마감임박에만 `--d0-fg` 적 1색. 분류별 파스텔 색(매체별 tint 등)은 쓰지 않는다.
   매체 구분은 18px 플랫 SVG 아이콘 **모양**으로만 한다(아이콘 면은 중립 `--icon-bg`/`--icon-fg`).
5. **박스 안 박스 금지** — 개별 카드에 테두리·그림자를 두지 않는다. 흰 그룹 카드 1장 + 1px 헤어라인 행 구분선만.
   테두리·그림자·장식 배지·이모지·그라데이션·글로우를 더하지 않는다.
6. **상태 표시만 남긴다** — 행의 정보는 3줄 고정 슬롯(제목 / 경품 / 메타: D-Day·조건·기관·인원·경쟁률).
   별도 배지 칩을 덧붙이지 않는다.
7. **모바일 1줄 가독성** — 390px에서 헤더·탭 5개·필터 칩 4개가 가로 스크롤 없이 한 줄에 들어와야 한다.
   카드 여백을 줄여(가로 12px) 제목 줄 폭을 확보하고, 접힌 행 높이는 데스크톱·모바일 모두 같다.

## 2. 토큰 (`:root`, 다크 모드는 `@media (prefers-color-scheme: dark)`에서 값만 교체)

| 역할 | 라이트 | 다크 |
|---|---|---|
| 바탕 `--bg` | `#F2F4F6` | `#101012` |
| 카드 면 `--surface` | `#FFFFFF` | `#1C1C20` |
| 보조 면 `--surface-2` | `#F2F4F6` | `#2C2C32` |
| 본문 `--text` | `#191F28` | `#F2F4F5` |
| 보조 `--muted` | `#6B7684` | `#8B95A1` |
| 희미 `--faint` | `#8B95A1` | `#7D8794` |
| 구분선 `--divider` | `#E5E8EB` | `#2A2A30` |
| 포인트 `--accent` | `#355C8A` | `#6B94C4` |
| D-0 `--d0-fg` | `#C94040` | `#E05252` |
| 매체 아이콘 면/선 `--icon-bg`/`--icon-fg` | `#F2F4F6`/`#6B7684` | `#2C2C32`/`#8B95A1` |

타이포 스케일: 18(브랜드) · 15(본문·검색) · 14.5(행 제목) · 13.5(탭·빈 상태) · 13(경품·보기 버튼) ·
12.5(메타·상태) · 12(칩·헤더 링크·푸터) · 11.5/11(모바일 보조 숫자·칩).

## 3. 간격·모양

- 좌우 rail 16px, 섹션 리듬 12px(검색→탭→구분선→칩→상태) → 16px(목록 앞).
- 행: `padding 12px 16px`(모바일 `12px 12px`), `gap 12px`, 헤어라인 좌우 inset = 행 좌우 padding과 동일.
  3줄 슬롯 합계 = 80px (모든 접힌 행 동일, 78~90px 허용).
- 라운드: 그룹 20 · 검색 14 · 버튼 10 · 탭 8 · 칩·커피 알약 999.
- 검색창은 borderless 흰 면 46px, 지우기 버튼은 글자 대신 14px SVG(X).

## 4. 검증으로 고정된 스펙 (바꾸면 `verify_public_site.py` 실패)

`scripts/event_pipeline/verify_public_site.py`(162 체크)가 아래 값을 실측으로 고정한다.
디자인 개선은 이 값 **밖에서** 한다.

- 색·면: `--bg`/`--surface`/`--accent`/`--d0-fg`/`--divider` 값, 그룹 radius 20·테두리 0, 행 배경 투명·테두리 0, 헤어라인 1px.
- 타이포: 제목 `14.5px/600/-0.025em/1.3` nowrap ellipsis · 경품 `13px/-0.02em/1.3` muted ·
  메타 `12.5px/-0.015em` nowrap hidden, 글꼴 스택(`Apple SD Gothic Neo`→`Pretendard`→`Noto Sans KR`→`Malgun Gothic`),
  `word-break:keep-all`·`overflow-wrap:anywhere`, 탭 활성 `700`.
- 컨트롤: 검색 radius 14·높이 46, 탭 5개(같은 줄·투명 배경·구분선 1×14px), 구분선 1px, 칩 4개 알약 radius 999·면 `--surface`.
- 행: 매체 아이콘 36px 원형 SVG, 보기 버튼 `7px 13px`/13px/600/radius 10/`보기`,
  접힌 행 높이 78~90px 전부 동일, D-0 버튼만 `--accent-tint-strong`.
- 문구: 제목·푸터 2줄·링크 라벨(`보기`, `GitHub Issues`, `Buy Me a Coffee`)·외부 URL 3종 외 금지.

## 5. 이번 폴리싱에서 한 것 (2026-12-30, `style/anti-slop-ui-polish`)

- 매체별 파스텔 tint 8토큰 → 중립 `--icon-bg`/`--icon-fg` 2토큰(60/30/10). 죽은 토큰(`--accent-hover`, `--accent-tint`, `--dfar-fg`, `--warn-fg`) 삭제.
- 좌우 rail 20/14/18/11px 혼재 → 16px 통일, 행 `12px 16px`(모바일 `12px 12px`, 아이콘 32px) → 행 높이 84→80px.
- 굵기 500 전량 400으로(브랜드 700→600), `tabular-nums`를 메타·상태·끝 문구까지 확장.
- 검색 지우기 `✕` 글리프 → 14px SVG, 탭·칩·커피 높이/간격 4pt 정렬(모바일 탭 36·칩 30).
