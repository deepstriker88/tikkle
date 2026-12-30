# tikkle 무단 파싱 방지 — 절충안 & Cloudflare 무료 연동 가이드

이 문서는 tikkle(티끌모아) 공개 사이트에 적용한 **무단 대량 파싱 방지 절충안**과,
GitHub Pages(정적 호스팅)의 한계를 보완하는 **Cloudflare 무료 플랜 WAF · Rate-Limit · Bot Fight Mode** 연결 방법을 정리한 것입니다.

> 핵심 원칙: **검색·요약(AI 인용) 유입은 살리고, 벌크 원본 복제와 학습·대량 수집 봇은 줄인다.**

---

## 1. GitHub Pages(정적)에서 실제로 가능한 것 · 한계

| 항목 | 정적 GitHub Pages 단독 | 비고 |
|---|---|---|
| `robots.txt` 차단 규칙 | ⭕ 게시 가능 | **규칙을 따르는 봇에게만** 효력. 악성 스크래퍼는 무시 가능 |
| `llms.txt` · `rss.xml` 요약으로 축소 | ⭕ | 유입용 요약(최신 20건)만 노출, 원문 직링크·전체 JSON 덤프 제거 |
| HTML/JSON 접근 자체를 막기 | ❌ | 브라우저가 받는 공개 정적 파일은 URL만 알면 누구나 조회 가능 |
| IP별 속도 제한 · 봇 차단 · 차단 응답(403/429) | ❌ | 서버측 로직이 필요 — **Cloudflare 프록시**를 앞단에 둘 때만 가능 |
| 접속 로그 기반 이상 탐지 | ❌ | GitHub Pages는 원본 접근 로그 미제공 |

**솔직한 결론**: GitHub Pages만으로는 "100% 차단"이 불가능합니다. 이 저장소의 절충안은
① 예의 있는 크롤러·학습 봇 차단(`robots.txt`), ② 벌크 덤프 노출 축소(`llms.txt`·`rss.xml`),
③ 진짜 차단·속도 제한은 **Cloudflare 무료 플랜**으로 해결하는 구조입니다.

---

## 2. 저장소에 이미 적용된 절충안 (코드 반영 완료)

| 파일 | 내용 |
|---|---|
| `robots.txt` (빌더가 매 실행 생성 · 저장소 루트 미러) | `/data/`, `/data/public_events.json`, `/data/events.json`, `/scripts/`, `/mcp/` 차단. `Bytespider`·`CCBot`·`GPTBot`·`ClaudeBot`·`Google-Extended`·`Applebot-Extended`·`Amazonbot`·`meta-externalagent`·`cohere-ai`·`Diffbot`·`Scrapy` 등 학습·대량 수집 봇 `Disallow: /`. **홈 `/`, `llms.txt`, `rss.xml`은 허용** |
| `llms.txt` | 최신 **20건 요약**(유형·제목·기관·마감일) + tikkle 페이지 주소만. 전체 JSON 경로·스키마 덤프·외부 원문 직링크 없음 |
| `rss.xml` | 최신 **20건 요약**만. 아이템 `<link>`는 tikkle 페이지 주소, 설명에 원문 직링크(`원문:`) 없음 |
| `data/rss_radar.xml` | 0토큰 레이더 RSS는 기존 그대로(100건 · 공식 원문 링크) — `/data/` 로봇 차단으로 크롤러 유입과 분리 |
| `data/*.json` | 웹 화면 렌더링·MCP·API v1용으로 유지. `robots.txt`로 크롤러 차단 |

검증: `python3 scripts/event_pipeline/selftest.py`의 `test_anti_scrape_compromise`가 위 내용을 회귀 검사합니다.

---

## 3. Cloudflare 무료 플랜 5분 연결 (3단계)

> 전제: **커스텀 도메인**(예: `tikkle.example.com`)이 필요합니다. Cloudflare 무료 플랜은
> `*.github.io` 도메인에는 적용할 수 없고, 내 도메인을 Cloudflare DNS에 연결해 **프록시(주황 구름)**를
> 켜야 트래픽이 Cloudflare를 거칩니다. (도메인 미보유 시 이 단계는 생략하고 GitHub Pages 절충안만 유지)

### 1단계 — GitHub Pages 커스텀 도메인 연결
1. 저장소 **Settings → Pages → Custom domain**에 `tikkle.example.com` 입력 → Save.
   (DNS 검증 전에는 `Custom domain status`가 대기 상태일 수 있음 — 아래 2단계에서 DNS를 만듭니다)
2. **Enforce HTTPS** 체크(인증서 발급까지 몇 분~수십 분 소요).
3. GitHub Pages에 커스텀 도메인을 다는 순간 사이트는 **도메인 루트**(`https://tikkle.example.com/`)로 서빙됩니다.
   (프로젝트 URL `https://deepstriker88.github.io/tikkle/`의 `/tikkle/` 경로는 붙지 않습니다)

### 2단계 — Cloudflare 사이트 추가 + DNS (프록시 ON)
1. Cloudflare 대시보드 → **Add a site** → `example.com` 입력 → **Free** 플랜 선택.
2. 도메인 등록기관(가비아·Namecheap 등)에서 **네임서버를 Cloudflare가 준 2개**로 변경.
3. Cloudflare **DNS → Records**에서:
   - 타입 `CNAME` · 이름 `tikkle` · 대상 `deepstriker88.github.io` · **Proxy status: Proxied(주황 구름)**
   - (루트 도메인도 쓸 경우) `CNAME` 이름 `@` · 대상 `deepstriker88.github.io` · Proxied
4. **SSL/TLS → Overview** → 모드 **Full (strict)** (GitHub Pages HTTPS 인증서 발급 완료 후).
   인증서가 아직 없으면 임시로 **Full** → 발급 후 Full (strict)로 변경. **Always Use HTTPS** ON.

### 3단계 — Bot Fight Mode + Rate-Limit 규칙
1. **Security → Bots → Bot Fight Mode: On** (무료).
   - 자동화 봇의 상당수를 챌린지/차단합니다. 켠 뒤 Googlebot·Bingbot 등 검색 봇 색인이 유지되는지 Search Console에서 확인하세요.
2. **Security → WAF → Rate limiting rules → Create rule** (무료 플랜 제공 범위 1개 이상):

   | 필드 | 값 예시 |
   |---|---|
   | 이름 | `tikkle-data-ratelimit` |
   | 표현식(Expression) | `(starts_with(http.request.uri.path, "/data/"))` *(커스텀 도메인 연결 후 경로 기준. `/tikkle/data/`로 서빙 중이면 `or starts_with(http.request.uri.path, "/tikkle/data/")` 추가)* |
   | 요청 수 / 기간 | `30` requests per `1` `minute` · **Same IP** |
   | 조치(Action) | `Block` (또는 `Managed Challenge`) · 기간 `1 hour` |

   - **주의**: `/data/`를 WAF 커스텀 룰로 "무조건 차단"하면 웹 화면이 `data/events.json`·`data/meta.json`을
     못 불러와 **사이트가 깨집니다**. 반드시 위처럼 **속도 제한(Rate limit)** 으로 낮은 빈도만 허용하세요.
     (정상 방문자는 페이지당 1~2회 요청 → 30회/분이면 충분)
3. (선택) **Security → WAF → Custom rules**로 학습 봇 UA 차단 (`robots.txt`를 무시하는 봇 대비):
   - 표현식 예: `(http.user_agent contains "Bytespider") or (http.user_agent contains "CCBot") or (http.user_agent contains "GPTBot") or (http.user_agent contains "ClaudeBot") or (http.user_agent contains "Amazonbot") or (http.user_agent contains "meta-externalagent")`
   - 조치: `Block`. 무료 플랜의 커스텀 룰 개수 한도는 대시보드에서 확인하세요.

### 연결 확인 체크리스트
```bash
curl -sI https://tikkle.example.com/robots.txt        # 200 · text/plain · server: cloudflare
curl -sI https://tikkle.example.com/data/events.json  # 200 · server: cloudflare · cf-ray 헤더 확인
for i in $(seq 1 60); do curl -s -o /dev/null -w "%{http_code}\n" \
  https://tikkle.example.com/data/events.json; done   # 같은 IP 반복 → 429 확인 (Rate-Limit 동작)
```
- `server: cloudflare` · `cf-ray` 헤더가 보이면 프록시 경유 성공입니다.
- GitHub Actions 일일 커밋(`daily-update.yml`)은 푸시 경로라 Cloudflare와 무관하게 그대로 동작합니다.
- DNS 변경 직후에는 GitHub Pages 커스텀 도메인 인증서가 다시 발급될 수 있으니 Pages 설정의 인증서 상태를 확인하세요.

---

## 4. 더 강한 차단이 필요할 때 (추후 선택)

정적 파일을 아예 비공개로 만들려면 서버측이 필요합니다:
- **MCP/AI 공개용**: 현행 유지(공개 `data/*.json` + 스키마 v1) — 유입·생태계 우선.
- **전체 데이터 보호**: Cloudflare Worker(무료 한도 내) 또는 소형 API 서버에서 토큰/허용 UA만 통과 +
  짧은 캐시(예: `Cache-Control`)로 원본 대량 다운로드 제한. 앱 출시·유료화 로드맵(`docs/APP_AND_MONETIZATION_ROADMAP.md`)과 함께 검토.
