# tikkle 앱·MCP·유료화 로드맵 (v1)

> 대상: `deepstriker88/tikkle` (사이트 https://deepstriker88.github.io/tikkle/)
> 기준 데이터: 2026-12-29 공개 JSON (`data/events.json` 1,901건 · `data/radar.json` 213건 · `data/meta.json`)
> 원칙: **서버비 0원 · 0토큰 수집 유지 · 개인정보 0 · 공개 데이터는 계속 무료**

---

## 0. 한 장 요약

| 단계 | 무엇을 | 비용 | 선행 조건 |
|---|---|---|---|
| **Phase 0 (완료)** | 공통 JSON API v1 스키마 + 읽기 전용 MCP 서버 `tikkle-mcp` | 0원 | 없음 (이 PR) |
| **Phase 1** | Flutter 앱 (Android 먼저 → iOS) 2탭 읽기 전용 | Android 등록 1회 $25 · iOS $99/년 (개발자 계정) | 겸직 사전 확인(§3) |
| **Phase 2** | Freemium(Pro) 인앱결제 | 스토어 수수료 15~30% | 겸직 허가 승인 후 |
| **Phase 3** | (선택) 원격 MCP(HTTP)·푸시 알림 | 서버비 발생 → 보류 | 구독 수익으로 서버비 충당 가능할 때 |

- 앱·MCP 모두 기존 정적 JSON(`data/*.json`)만 읽는다. **새 서버·DB가 없다.**
- 유료화는 **현 직장(공기업)의 겸직 허가가 선행**이다. 허가 전에는 무료·후원만 유지한다.

---

## 1. Flutter Android + iOS 앱 — 최소 버튼 · 2탭

### 1.1 컨셉
현재 웹(`index.html`)의 "한 화면 피드"를 그대로 앱 셸에 옮긴다. 로그인·회원가입·댓글·응모 기능은 없다(응모는 공식 원문 `official_url`로 보낸다). 화면 요소는 **2개 탭 + 새로고침 1버튼 + 카드**가 전부다.

### 1.2 화면 구조

```
┌────────────────────────────────────┐
│  티끌모아 tikkle            [↻]     │  ← AppBar: 로고(텍스트) + 새로고침 1버튼
├────────────────────────────────────┤
│  (탭 1) 오늘 마감   (탭 2) 0토큰 레이더 │  ← BottomNavigationBar 2탭
├────────────────────────────────────┤
│  D-0 · 12/29                       │
│  LG유플러스 기업 블로그 초성 퀴즈       │  ← 카드 1장 = 3줄 고정
│  올리브영 모바일 상품권 1만원 (10명)     │
│  블로그 · LG유플러스            원문 › │
└────────────────────────────────────┘
```

| 탭 | 데이터 | 표시 | 동작 |
|---|---|---|---|
| **오늘 마감** (기본) | `data/events.json` 중 `d_day` 0~1 (필요시 상단 세그먼트 없이 D-0만 → 스크롤로 D-1) | 마감 임박순 카드 리스트, 카드 3줄(제목 / 경품 / `D-n · 매체 · 기관`) | 카드 탭 → `official_url`을 외부 브라우저로 열기, 당겨서 새로고침 |
| **0토큰 레이더** | `data/radar.json` (`items`) | 같은 카드 + `radar_tags` 한 줄, 관측 경쟁률(`competition`) 있으면 표시 | 동일 |

- 새로고침 1버튼(AppBar `↻`) = `data/meta.json` → `generated_at`이 바뀌었을 때만 JSON 재요청(캐시 검증). 마지막 갱신 시각은 AppBar 아래 한 줄(`갱신 2026-12-29 20:43`)로만 표시.
- 필터·검색·설정 버튼은 **무료판에 넣지 않는다**(Pro 영역, §2).
- 다크 모드는 시스템 설정 따라가기(별도 버튼 없음).

### 1.3 기술 설계 (서버 0)

| 항목 | 선택 | 이유 |
|---|---|---|
| 프레임워크 | Flutter (Dart 3 / Material 3) | Android·iOS 한 코드, 위젯 내장 |
| HTTP | `package:http` | 단순 GET 3개(`events.json`, `radar.json`, `meta.json`) |
| 캐시 | `shared_preferences`에 마지막 성공 JSON 문자열 + `generated_at` 저장 | 오프라인·비행기 모드에서 마지막 데이터 표시 |
| 외부 링크 | `url_launcher` (`LaunchMode.externalApplication`) | 공식 원문을 앱 밖 브라우저로 |
| 상태관리 | `StatefulWidget` + `FutureBuilder` (Riverpod 등 미도입) | 화면 2개에 상태 라이브러리 불필요 |
| 직렬화 | 수동 `Event.fromJson` (build_runner 미사용) | 필드 22개, 스키마 v1 고정 |

**데이터 로딩 규칙**
1. 앱 시작 → 캐시(shared_preferences) 있으면 즉시 그린다.
2. 이어서 `meta.json`(≈1KB) GET → `generated_at`이 캐시와 다르면 `events.json`·`radar.json` GET(타임아웃 8초, 최대 16MB).
3. 실패(오프라인·404) → 캐시 유지 + 하단 스낵바 1줄 `오프라인 · 마지막 갱신 12-29 20:43`.
4. `d_day`는 서버 갱신 시각 기준 값이므로, 앱에서 날짜가 바뀌면 `deadline`과 오늘 날짜 차이로 다시 계산해 표시(마감 지난 카드는 흐리게).

**권장 폴더 구조**
```
lib/
  main.dart                 # MaterialApp + BottomNavigationBar 2탭
  models/event.dart         # API v1 event (api_v1.schema.json과 1:1)
  services/tikkle_api.dart  # GET 3종 + 캐시 + generated_at 검증
  screens/closing_screen.dart
  screens/radar_screen.dart
  widgets/event_card.dart
test/
  event_model_test.dart     # data/events.json 샘플 픽스처 파싱 테스트
  api_contract_test.dart    # api_v1.schema.json 필수 필드 존재 확인
```

### 1.4 스토어 출시 메모
- **Android 먼저**: Google Play Console 개발자 계정 1회 $25. 개인 계정은 신규 앱에 **비공개 테스트(테스터 12명 · 14일 연속)** 요건이 있다(정책은 바뀌므로 등록 시점에 최신 요건 확인). 앱 등급 설문: 광고 없음·과금 없음·개인정보 수집 없음.
- **iOS**: Apple Developer Program $99/년. App Store Review Guideline 4.2(최소 기능) 대비 — 공개 데이터 뷰어지만 카드·딥링크·오프라인 캐시가 있어 통상 통과 가능. 데이터 출처(공식 원문 링크) 표기와 수정·삭제 요청 창구(GitHub Issues 링크)를 앱 정보 화면이 아니라 **카드의 원문 링크와 AppBar 아래 1줄**로 최소 표기.
- 앱에 수집하는 개인정보: **0** (계정 없음·분석 SDK 없음). 스토어 데이터 보안 양식은 "수집 안 함".
- 데이터 신선도 고지: 앱 설명에 "매일 03:00 KST 자동 갱신, 응모 조건은 공식 원문 확인"을 적는다.

---

## 2. 무료 vs Pro 기능 경계 (Freemium)

### 2.1 원칙
- **무료 = 지금 공개된 그대로.** 전체 이벤트 목록·마감 임박·0토큰 레이더·공식 원문 링크는 앞으로도 무료. (웹·JSON·MCP·`llms.txt`도 무료 유지 — 생태계·검색 유입의 기반)
- **Pro = "알림·개인화"만.** 서버비 0 원칙을 깨지 않도록 Pro 기능은 전부 **기기 로컬에서 동작**해야 한다.
- 유료의 이유가 "데이터 잠금"이 아니라 "편의(놓치지 않게 알려 주기)"가 되게 한다.

### 2.2 기능표

| 기능 | 무료 | Pro | 구현 위치 |
|---|:---:|:---:|---|
| 전체 이벤트 피드(마감 임박순), 무한 스크롤 | ✅ | ✅ | 공개 `events.json` |
| 0토큰 레이더(로그인 불필요·무료·D-0~D-1) | ✅ | ✅ | 공개 `radar.json` |
| 공식 원문 링크 열기 | ✅ | ✅ | `official_url` |
| 매체 필터 1개(인스타/유튜브/블로그/설문 중 택1) | ✅ | ✅ | 로컬 필터 |
| **키워드 알림**(저장한 단어가 새 이벤트에 나오면 알림) | — | ✅ | 로컬 저장 + 로컬 알림 |
| **마감 전날·당일 아침 알림**(저장한 이벤트) | — | ✅ | `flutter_local_notifications` 로컬 예약 |
| **저장 검색 / 다중 필터**(매체+무로그인+무료+5만원 이하 동시) | — | ✅ | 로컬 |
| 관심 이벤트 **북마크** | — | ✅ | 로컬 저장 |
| 광고 제거(광고를 넣는 경우에만) | — | ✅ | — |

- Pro 가격 제안: **월 1,900원 / 연 14,900원**(7개월 값) — 국내 생산성·알림 앱의 저가 구간. 출시 전 실제 경쟁 앱 가격을 다시 조사해 확정한다. 가격은 **인앱 상품 설정값**이라 언제든 바꿀 수 있다.
- 알림을 Pro의 핵심으로 두되, **진짜 푸시(FCM/APNs)는 Phase 3 보류**: 푸시 발송에 서버(또는 FCM 관리)가 필요해 서버비 0 원칙과 충돌한다. Phase 2의 "알림"은 앱을 한 번이라도 연 뒤 기기에 예약된 로컬 알림이며, 새 이벤트 감지는 앱 실행·백그라운드 갱신 시점에 이뤄진다고 앱 안에 정직하게 적는다.
- Pro 잠금은 기기 로컬 플래그(스토어 영수증 검증 결과 캐시)로만 판정한다. 우회를 막는 DRM·계정 서버는 만들지 않는다(비용·개인정보 0 유지).

### 2.3 결제 방식
- 앱 안에서 여는 디지털 기능은 **Google Play Billing / App Store 인앱결제**로만 판매한다(외부 결제 링크 유도는 스토어 정책 위반).
- 구독 상태 관리는 초기에는 직접(스토어 영수증/구매 토큰 확인)보다 **RevenueCat 무료 티어**(월 $0, 일정 매출 초과 시 과금)가 구현이 단순하다. RevenueCat 도입 시 "RevenueCat·Google·Apple이 처리하는 정보"가 생기므로 데이터 보안 양식에 '구매 내역'만 기재한다(개인 식별 정보는 수집하지 않음).
- 세금·정산: 스토어가 대금을 정산하면 **사업소득(또는 부업 소득)**으로 기록된다. 무엇으로 신고되는지는 계약 형태에 따라 다르므로 첫 정산 전에 세무 상담 1회. 앱스토어 개발자 계정은 **본인 개인 계정**으로 만들고 회사 명의·회사 메일·회사 기기·업무시간을 쓰지 않는다.

### 2.4 유료화 전에 반드시 남기는 기록
- 가격·무료 경계 변경 이력은 `docs/`에 날짜와 함께 남긴다(사용자에게 유리한 방향으로만: 무료 축소는 공지 30일 전).
- 결제 실패·환불 문의 창구: App Store/Play 정책에 따르되, 앱 정보에 GitHub Issues 링크 1줄.

---

## 3. ⚠️ 공기업 겸직 허가 사전 체크 (현 직장 재직 기준)

> 이 문서는 공개 저장소에 올라가므로 회사 이름은 적지 않는다. 실제 확인은 본인이 소속 기관 인사·감사 부서에 직접 한다.

> **이 절은 법률 자문이 아니다.** 유료화(수익 발생)를 시작하기 전에 소속 기관 인사·감사 부서에 서면으로 확인하고, 그 답을 받은 뒤에 진행한다.

### 3.1 왜 먼저 확인해야 하나
- 「공공기관의 운영에 관한 법률」 제37조는 임직원이 **겸직(영리업무)**을 하려면 소속 기관장의 승인을 받도록 한다. 유료 앱 구독 판매는 "금전적 대가가 계속 발생하는 영리활동"으로 볼 수 있어, 무료 공개 프로젝트와 달리 **겸직 승인 대상인지 사전 확인**이 필요하다.
- 소득은 국세청에 남는다(사업소득·기타소득). 공기업은 감사·징계 자료로 소득 이력을 확인할 수 있다는 점을 전제로 판단한다.
- 유료화뿐 아니라 **후원(Buy Me a Coffee)**도 반복·계속되면 소득이 된다. 지금 있는 후원 링크는 금액이 0원이어도 수익화 시작으로 보고 같은 기준으로 확인한다.

### 3.2 사전 체크리스트 (유료화 D-30)

| # | 확인 항목 | 확인 방법 | 결과 기록 |
|---|---|---|---|
| 1 | 유료 앱 구독 판매가 겸직 승인 대상인가 | 인사(노무)·감사 부서에 서면 질의(앱명 `tikkle`, 수익 형태: 스토어 인앱결제) | 답변 문서 보관 |
| 2 | 겸직 허가 신청서 제출·승인 여부 | 사내 규정의 겸직 허가 절차 | 승인 번호·일자 |
| 3 | 회사 명칭·로고·업무자료·업무시간·회사 기기/메일 미사용 | 본인 점검 | 자기확인 기록 |
| 4 | 사업자등록 필요 여부(스토어 정산 형태) | 세무 상담 1회 · 국세청 | 등록 여부·일자 |
| 5 | 기존 사업 계정(EZTOOLGO·Paddle 등)과 합산 여부 | 정산 계좌·사업자 명의 확인 | 분리/합산 결정 |
| 6 | 앱스토어 개발자 계정 명의 | Google/Apple 가입 정보 | 개인 명의 확인 |
| 7 | 3.3% 원천징수·종합소득세 합산 신고 | 세무 상담 | 신고 계획 |
| 8 | 무료 공개 데이터(웹·JSON·MCP)는 계속 무료 유지 | 릴리스 체크 | 변경 없음 |

### 3.3 지금 단계(Phase 0~1, 무료)에서의 선
- 무료 공개(웹·JSON API·MCP 서버·앱 무료판)는 수익이 0원이므로 기존 무료 공개 프로젝트와 같은 선 위에 있다. 그래도 ① 회사 이름·로고·업무시간·업무자료를 쓰지 않고 ② 앱 설명·저장소에 회사와의 관계를 암시하지 않으며 ③ 후원 링크를 유료 기능처럼 안내하지 않는다.
- 유료 기능 코드·상품 등록은 **승인 전까지 만들지 않는다**(심사·검토 중인 상태를 만들지 않기 위해). Phase 2 착수 조건은 §3.2의 1·2번 답변이다.

---

## 4. MCP 연동 — 1줄 설정 예시

`mcp/tikkle_mcp.py`는 **표준 라이브러리만** 쓰는 읽기 전용 stdio MCP 서버다. Python 3.9+ 만 있으면 된다(`pip install` 없음).

### 4.1 도구 4개

| 도구 | 인자 | 하는 일 |
|---|---|---|
| `search_events` | `query`, `channel`, `max_days_left`, `free_only`, `limit` | 제목·기관·경품·참여방법에서 단어 검색(AND), 매체·마감 D-N·무료 필터. 마감 임박순, limit 1~50(기본 20) |
| `get_closing_soon` | `days`(0~30, 기본 3), `channel`, `limit` | 오늘부터 `days`일 안 마감 이벤트 |
| `get_high_value` | `min_prize_hint`(원, 기본 50000), `limit` | 5만원 초과 플래그 + 경품 문구 금액 추정치로 큰 경품부터. `prize_estimate_krw`는 추정치 |
| `get_competition_radar` | `limit` | 0토큰 레이더(D-0~D-1·무로그인·무료·기프티콘/IT) + 관측 경쟁률 |

- 반환: `{api_version:"1", data_source, generated_at, count, total_matched, limit, items:[...]}` — `items`는 `schemas/api_v1.schema.json`의 `event` 객체 그대로다.
- 데이터 출처: 로컬 `data/*.json`이 있으면 로컬, 없으면 공개 URL `https://deepstriker88.github.io/tikkle/data/*.json`만 읽는다(고정 호스트, 읽기 전용, 개인정보·쓰기·외부 호출 0).
- `--source remote` 로 띄우면 원격 우선, 실패 시 로컬 JSON으로 **오프라인 폴백**(결과의 `data_source: "local_fallback"`).

### 4.2 Claude Desktop
`claude_desktop_config.json` (macOS `~/Library/Application Support/Claude/`, Windows `%APPDATA%\Claude\`)에 추가:

```json
{
  "mcpServers": {
    "tikkle": {
      "command": "python3",
      "args": ["/절대경로/tikkle/mcp/tikkle_mcp.py"]
    }
  }
}
```

### 4.3 Cursor
프로젝트 `.cursor/mcp.json` (또는 전역 `~/.cursor/mcp.json`):

```json
{
  "mcpServers": {
    "tikkle": {
      "command": "python3",
      "args": ["/절대경로/tikkle/mcp/tikkle_mcp.py", "--source", "remote"]
    }
  }
}
```

### 4.4 Codex CLI
`~/.codex/config.toml`:

```toml
[mcp_servers.tikkle]
command = "python3"
args = ["/절대경로/tikkle/mcp/tikkle_mcp.py"]
```

### 4.5 예시 프롬프트
- "tikkle에서 오늘 마감하는 무료 이벤트 중 네이버페이 주는 것 5개만 보여줘" → `search_events(query="네이버페이", max_days_left=0, free_only=true, limit=5)`
- "이번 주 안에 마감하는 유튜브 이벤트 알려줘" → `get_closing_soon(days=7, channel="youtube")`
- "10만원 넘는 경품 이벤트 골라줘" → `get_high_value(min_prize_hint=100000)`
- "0토큰 레이더에서 경쟁률 낮은 것부터 보여줘" → `get_competition_radar(limit=50)`

### 4.6 원격 MCP(HTTP)는 보류
HTTP 전송(Streamable HTTP) MCP 서버는 호스팅이 필요해 서버비가 든다. GitHub Pages는 정적 전용이라 SSE/HTTP MCP를 못 띄운다. 수요가 확인되면 Cloudflare Workers 무료 티어 등으로 별도 검토(Phase 3).

---

## 5. 공통 JSON API v1

| 파일 | 문서 종류(`$defs`) | 내용 |
|---|---|---|
| `data/events.json` | `events_document` | 전체 이벤트 배열(마감 오름차순, 마감 미표기 맨 뒤) |
| `data/instagram.json` 등 매체별 4종, `data/closing_soon.json` | `events_document` | 같은 `event` 객체 배열 |
| `data/radar.json` | `radar_document` | `{generated_at, criteria, count, items:[event + radar_tags]}` |
| `data/meta.json` | `meta_document` | `{name, generated_at, total, platforms, d0..d3, …, files}` |

- 스키마: `schemas/api_v1.schema.json` (JSON Schema draft 2020-12)
- 검증: `python3 schemas/validate_api_v1.py` → `data/*.json` 8종 검증, `--self-test` → 양성·하위호환·음성 픽스처 22개.
- **하위호환 규칙**: v1 안에서 새 필드 추가 가능(additionalProperties 허용). `participants`·`competition`·`competition_source`는 optional(v1.1 추가 — 없던 시절 데이터도 유효). 필드 제거·의미 변경은 v2.
- 스키마는 웹·MCP·Flutter 앱의 **계약(contract)**이다. 앱 모델(`event.dart`)과 테스트 픽스처도 이 스키마에서 파생시킨다.

---

## 6. 마일스톤·검증

| 시점 | 일 | 완료 기준 |
|---|---|---|
| 완료(2026-12-29) | API v1 스키마 + 검증기 + `tikkle-mcp` + 이 문서 | `validate_api_v1.py` 8/8 PASS · `mcp/test_tikkle_mcp.py` 26/26 PASS · 기존 `selftest.py` ALL PASS |
| Phase 1a | Flutter 프로젝트 + 2탭 + 캐시 + 원문 링크 | Android 실기기에서 비행기 모드 캐시·온라인 갱신 확인 |
| Phase 1b | Android 비공개 테스트 → 정식 출시(무료) | Play Console 승인 |
| Phase 1c | iOS 출시(무료) | App Store 승인 |
| Phase 2 | Pro(로컬 알림·키워드·다중 필터) | §3.2 승인 후 · 인앱결제 샌드박스 → 실결제 1건 확인 |

### 미검증·한계
- 실제 스토어 심사·정책 요건은 2026-12-29 기준 일반 지식이며, 등록 시점에 Play Console·App Store Connect에서 다시 확인해야 한다.
- 겸직·세무 판단은 법률·세무 자문이 아니다. §3.2 서면 확인 전에는 유료화를 착수하지 않는다.
- `prize_estimate_krw`(MCP `get_high_value`)는 경품 문구 정규식 추정이라 부정확할 수 있다(예: "500만원 이상 입금 시" 같은 조건부 문구).
- MCP 원격(HTTP) 전송과 실시간 푸시는 이 로드맵에서 구현하지 않는다.
