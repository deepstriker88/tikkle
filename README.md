# tikkle (티끌모아)

한국 공식 경품·이벤트 실시간 모음 피드 — 인스타그램·유튜브·블로그·설문/퀴즈 이벤트를 마감 임박순으로 모아 보여 주는 무료 공개 사이트입니다. 공식 원문 링크와 사실 메타데이터만 수록합니다.

**사이트:** https://deepstriker88.github.io/tikkle/ · 매일 03:00 KST GitHub Actions 자동 갱신

## 한눈에 보는 기능

- **이벤트 한 화면** — 인스타·유튜브·블로그·설문/퀴즈 이벤트를 마감 임박순 카드로 보여 주고, 무한 스크롤로 이어서 봅니다.
- **한눈에 조건** — 남은 날짜(D-0·D-1…), 5만 원 초과 여부, 로그인 필요 여부, 관측 경쟁률(있을 때만)을 표시해 고르기 쉽습니다.
- **0토큰 레이더** — D-0~D-1 · 무로그인 · 무료 · 기프티콘/IT·공구·데스크만 추린 `data/radar.json`과 `data/rss_radar.xml`.
- **매일 자동 수집** — 21개 공개 출처(유튜브 키워드 25개·채널 209곳 포함)에서 새 이벤트를 모으고, 두 겹 핑거프린트로 이미 본 이벤트를 걸러 냅니다. 유튜브는 제목(1단)에 이벤트가 없어도 설명란(RSS 동봉·추가 요청 0·2단)과 최근 7일 영상의 고정댓글·한국어 자동자막(3단)까지 스캔해 놓치지 않습니다. 마감 지난 항목·과거 연도·중복·깨진 글자는 자동 정화합니다.
- **공식 원문만** — 공식 원문 링크와 사실 정보만 싣고 본문·이미지는 재배포하지 않습니다. 수정·삭제 요청은 GitHub Issues로 받습니다.
- **앱·AI도 읽기 쉬움** — 공통 JSON API v1 스키마, RSS 2.0, `llms.txt`, 읽기 전용 MCP 서버(`mcp/tikkle_mcp.py`).

## 3줄 사용법

1. https://deepstriker88.github.io/tikkle/ 을 엽니다(가입·앱 설치 불필요).
2. 카드에서 마감일과 조건을 확인한 뒤 `원문 보기`로 공식 이벤트에 응모합니다.
3. 자동으로 쓰려면 `rss.xml`(최신 20건 요약) · `llms.txt`를 읽습니다. 전체 데이터는 사이트 화면·공개 API v1 스키마 기준이며, 대량 크롤링·재배포는 금지합니다(아래 수집 정책).

## 데이터 경로

| 데이터 | 경로 |
|---|---|
| 전체 이벤트 (JSON) | https://deepstriker88.github.io/tikkle/data/events.json |
| 마감 임박 D-0~D-3 (JSON) | https://deepstriker88.github.io/tikkle/data/closing_soon.json |
| 매체별 분할 (JSON) | `data/instagram.json` · `data/youtube.json` · `data/blog.json` · `data/survey.json` |
| 메타 (갱신 시각·건수) | https://deepstriker88.github.io/tikkle/data/meta.json |
| 0토큰 레이더 (JSON) | https://deepstriker88.github.io/tikkle/data/radar.json |
| RSS 2.0 | https://deepstriker88.github.io/tikkle/rss.xml |
| 레이더 RSS 2.0 | https://deepstriker88.github.io/tikkle/data/rss_radar.xml |
| AI·봇용 안내서 | https://deepstriker88.github.io/tikkle/llms.txt |

스키마·갱신 일정 등 자세한 안내는 `llms.txt`를 참고하세요.

## 수집·스크래핑 정책 (무단 대량 파싱 방지 절충안)

검색·요약(AI 인용) 유입은 살리고, 벌크 원본 복제와 학습·대량 수집 봇은 줄이는 절충안을 적용했습니다.

- **`robots.txt`** — `/data/` 벌크 원본 경로(`public_events.json`·`events.json` 등)와 학습·대량 수집 봇(`Bytespider`·`CCBot`·`GPTBot`·`ClaudeBot` 등)을 차단합니다. 메인 페이지 `/`, `llms.txt`, `rss.xml`은 검색·요약 유입용으로 열어 둡니다.
- **`llms.txt` · `rss.xml`** — 최신 20건 요약(유형·제목·기관·마감일)과 tikkle 페이지 주소만 내보내며, 외부 이벤트 원문 직링크·전체 JSON 덤프는 넣지 않습니다.
- **`data/rss_radar.xml`(0토큰 레이더)** — 기존 그대로(100건·공식 원문 링크) 유지하며, `/data/` 로봇 차단으로 크롤러 유입과 분리합니다.
- **실질 차단(Cloudflare 무료 WAF·Rate-Limit·Bot Fight Mode)** — GitHub Pages 정적 호스팅의 한계와 5분 연결 방법은 [`docs/ANTI_SCRAPE_CLOUDFLARE.md`](docs/ANTI_SCRAPE_CLOUDFLARE.md)를 보세요.

## 후원

☕ [Buy Me a Coffee](https://buymeacoffee.com/eztoolgo)

## 법적 안내

공식 원문 링크와 사실 메타데이터만 수록하며 본문·이미지 재배포는 하지 않습니다. 응모 조건과 기간은 각 이벤트의 공식 원문에서 확인하세요.
수정·삭제 요청: [GitHub Issues](https://github.com/deepstriker88/tikkle/issues) — 요청이 확인되면 해당 항목을 즉시 삭제합니다.
