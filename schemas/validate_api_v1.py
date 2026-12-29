#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""tikkle 공통 JSON API v1 스키마 검증기 (표준 라이브러리 전용, 의존성 0).

schemas/api_v1.schema.json(draft 2020-12 부분집합)으로 data/*.json 실제 문서를 검증한다.
서드파티 `jsonschema` 패키지 없이 동작하도록, 이 스키마가 쓰는 키워드만 구현한다:
  $ref(로컬) · oneOf · allOf · anyOf · type · required · properties ·
  additionalProperties(bool) · items · enum · const · pattern · minimum ·
  maximum · minLength · maxLength · minItems · maxItems · uniqueItems

실행:
  python3 schemas/validate_api_v1.py                 # 저장소 data/*.json 검증
  python3 schemas/validate_api_v1.py --data-dir DIR  # 다른 디렉터리 검증
  python3 schemas/validate_api_v1.py --self-test     # 양성·하위호환·음성 픽스처 자기검증
종료코드 0 = 전부 PASS, 1 = 실패.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
DEFAULT_SCHEMA = HERE / "api_v1.schema.json"
DEFAULT_DATA_DIR = HERE.parent / "data"

# 파일 이름 → 기대하는 문서 종류(스키마 $defs 키)
DOCUMENT_KINDS = {
    "events.json": "events_document",
    "closing_soon.json": "events_document",
    "instagram.json": "events_document",
    "youtube.json": "events_document",
    "blog.json": "events_document",
    "survey.json": "events_document",
    "radar.json": "radar_document",
    "meta.json": "meta_document",
}

_JSON_TYPES = ("null", "boolean", "integer", "number", "string", "array", "object")


def _is_type(value: Any, expected: str) -> bool:
    if expected == "null":
        return value is None
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected == "string":
        return isinstance(value, str)
    if expected == "array":
        return isinstance(value, list)
    if expected == "object":
        return isinstance(value, dict)
    raise ValueError(f"unknown schema type: {expected}")


def resolve_ref(root: dict, ref: str) -> dict:
    """로컬 JSON Pointer('#/...')만 허용한다. 외부 URL·비정상 포인터는 거부."""
    if not isinstance(ref, str) or not ref.startswith("#/"):
        raise ValueError(f"only local $ref is supported: {ref!r}")
    node: Any = root
    for raw in ref[2:].split("/"):
        key = raw.replace("~1", "/").replace("~0", "~")
        if isinstance(node, list):
            node = node[int(key)]
        elif isinstance(node, dict):
            if key not in node:
                raise ValueError(f"unresolvable $ref: {ref!r}")
            node = node[key]
        else:
            raise ValueError(f"unresolvable $ref: {ref!r}")
    return node


def validate_instance(value: Any, schema: dict, root: dict, path: str = "$") -> list[str]:
    """스키마의 부분집합으로 value를 검증해 오류 문자열 목록을 돌려준다."""
    errors: list[str] = []

    if "$ref" in schema:
        target = resolve_ref(root, schema["$ref"])
        errors.extend(validate_instance(value, target, root, path))
        # $ref 와 병행한 다른 키워드도 검사한다(draft 2020-12 동작).
        rest = {k: v for k, v in schema.items() if k != "$ref"}
        if rest:
            errors.extend(validate_instance(value, rest, root, path))
        return errors

    if "type" in schema:
        types = schema["type"]
        expected = [types] if isinstance(types, str) else list(types)
        if not any(_is_type(value, t) for t in expected):
            return [f"{path}: type {'|'.join(expected)} expected, got {type(value).__name__}"]

    if "const" in schema and value != schema["const"]:
        errors.append(f"{path}: must equal {schema['const']!r}")
    if "enum" in schema and value not in schema["enum"]:
        errors.append(f"{path}: {value!r} not in enum {schema['enum']!r}")

    if isinstance(value, str):
        if "minLength" in schema and len(value) < schema["minLength"]:
            errors.append(f"{path}: shorter than minLength {schema['minLength']}")
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            errors.append(f"{path}: longer than maxLength {schema['maxLength']}")
        if "pattern" in schema and re.search(schema["pattern"], value) is None:
            errors.append(f"{path}: does not match pattern {schema['pattern']!r}")

    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            errors.append(f"{path}: {value} < minimum {schema['minimum']}")
        if "maximum" in schema and value > schema["maximum"]:
            errors.append(f"{path}: {value} > maximum {schema['maximum']}")

    if isinstance(value, list):
        if "minItems" in schema and len(value) < schema["minItems"]:
            errors.append(f"{path}: fewer than minItems {schema['minItems']}")
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            errors.append(f"{path}: more than maxItems {schema['maxItems']}")
        if schema.get("uniqueItems"):
            seen = []
            for item in value:
                if item in seen:
                    errors.append(f"{path}: duplicate item {item!r}")
                    break
                seen.append(item)
        if "items" in schema:
            for i, item in enumerate(value):
                errors.extend(validate_instance(item, schema["items"], root, f"{path}[{i}]"))

    if isinstance(value, dict):
        for key in schema.get("required", []):
            if key not in value:
                errors.append(f"{path}: missing required field {key!r}")
        props = schema.get("properties", {})
        for key, sub in props.items():
            if key in value:
                errors.extend(validate_instance(value[key], sub, root, f"{path}.{key}"))
        if schema.get("additionalProperties") is False:
            for key in value:
                if key not in props:
                    errors.append(f"{path}: unexpected field {key!r}")

    for sub in schema.get("allOf", []):
        errors.extend(validate_instance(value, sub, root, path))

    if "anyOf" in schema:
        branch_errors = [validate_instance(value, sub, root, path) for sub in schema["anyOf"]]
        if all(branch_errors):
            errors.append(f"{path}: does not match anyOf")

    if "oneOf" in schema:
        branch_errors = [validate_instance(value, sub, root, path) for sub in schema["oneOf"]]
        ok = sum(1 for e in branch_errors if not e)
        if ok != 1:
            if ok == 0:
                # 가장 가까운(오류가 적은) 가지의 오류를 앞에 붙여 원인을 보여준다.
                best = min(branch_errors, key=len)
                errors.extend(best[:8])
                errors.append(f"{path}: matches none of oneOf ({len(branch_errors)} branches)")
            else:
                errors.append(f"{path}: matches more than one oneOf branch")

    return errors


def load_schema(path: Path = DEFAULT_SCHEMA) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def validate_event_document(doc: Any, schema_root: dict | None = None) -> list[str]:
    """events.json 형태 문서(array)를 검증한다."""
    root = schema_root if schema_root is not None else load_schema()
    kind_schema = {"$ref": "#/$defs/events_document"}
    return validate_instance(doc, kind_schema, root)


def validate_document(doc: Any, schema_root: dict | None = None) -> list[str]:
    """문서 종류를 자동 판별(스키마 최상위 oneOf)해 검증한다."""
    root = schema_root if schema_root is not None else load_schema()
    return validate_instance(doc, root, root)


def validate_named(doc: Any, filename: str, schema_root: dict | None = None) -> list[str]:
    """파일 이름으로 기대 문서 종류를 고정해 검증한다(잘못된 종류 문서를 잡아낸다)."""
    root = schema_root if schema_root is not None else load_schema()
    kind = DOCUMENT_KINDS.get(filename)
    if kind is None:
        return validate_document(doc, root)
    return validate_instance(doc, {"$ref": f"#/$defs/{kind}"}, root)


def validate_data_dir(data_dir: Path, schema_path: Path = DEFAULT_SCHEMA) -> dict[str, list[str]]:
    """data_dir 안의 API v1 문서 파일들을 검증해 {파일명: 오류 목록}을 돌려준다."""
    root = load_schema(schema_path)
    results: dict[str, list[str]] = {}
    for name in DOCUMENT_KINDS:
        p = Path(data_dir) / name
        if not p.is_file():
            results[name] = [f"missing file: {p}"]
            continue
        try:
            doc = json.loads(p.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            results[name] = [f"invalid JSON: {exc}"]
            continue
        results[name] = validate_named(doc, name, root)
    return results


def _base_event() -> dict:
    return {
        "id": "evt_0123456789ab",
        "platform": "blog",
        "agency": "테스트기관",
        "title": "테스트 이벤트",
        "prize": "네이버페이 1만원 (10명)",
        "winner_count": 10,
        "deadline": "2026-12-31",
        "d_day": 2,
        "announcement_date": None,
        "announcement_channel": "블로그 댓글",
        "method_summary": "댓글 작성",
        "is_over_50k": False,
        "requires_login": False,
        "requires_tag": False,
        "requires_story": False,
        "requires_fee": False,
        "region_limit": None,
        "official_url": "https://example.com/event/1",
        "updated_at": "2026-12-29T20:35:18+09:00",
    }


def self_test() -> int:
    """양성 픽스처 · 하위호환 픽스처 · 음성 픽스처로 검증기 자체를 확인한다."""
    root = load_schema()
    checks: list[tuple[str, bool, str]] = []

    def expect(name: str, doc: Any, ok: bool, filename: str | None = None) -> None:
        errs = validate_named(doc, filename, root) if filename else validate_document(doc, root)
        passed = (not errs) if ok else bool(errs)
        checks.append((name, passed, "; ".join(errs[:2])))

    full = _base_event()
    full.update({"participants": 1234, "competition": "~1:1,036", "competition_source": "한푼줍줍 집계"})
    expect("pos_event_minimal(optional 필드 없음=하위호환)", [_base_event()], True, "events.json")
    expect("pos_event_full(competition·participants 포함)", [full], True, "events.json")
    expect("pos_event_future_field(v1 새 필드 허용)", [dict(_base_event(), new_field="ok")], True, "events.json")
    expect("pos_events_empty", [], True, "events.json")

    radar_item = dict(full)
    radar_item["radar_tags"] = ["기프티콘·커피"]
    radar_doc = {
        "generated_at": "2026-12-29T20:43:20+09:00",
        "criteria": {"d_day": "0~1 (D-0~D-1)", "requires_login": False, "requires_fee": False, "tags": ["기프티콘·커피"]},
        "count": 1,
        "items": [radar_item],
    }
    expect("pos_radar_document", radar_doc, True, "radar.json")
    expect("pos_oneOf_autodetect_radar", radar_doc, True)

    meta_doc = {
        "name": "tikkle",
        "tagline": "한국 공식 경품·이벤트 실시간 모음 피드",
        "generated_at": "2026-12-29T20:43:20+09:00",
        "total": 1,
        "platforms": {"instagram": 0, "youtube": 0, "blog": 1, "survey": 0},
        "d0": 0, "d1": 0, "d2": 1, "d3": 0,
        "closing_soon": 1,
        "deadline_unknown": 0,
        "over_50k": 0,
        "under_50k_est": 1,
        "requires_login": 0,
        "no_login_est": 1,
        "update_schedule": "매일 03:00 KST (UTC 18:00)",
        "base_url": "https://deepstriker88.github.io/tikkle/",
        "support_url": "https://buymeacoffee.com/eztoolgo",
        "files": {k: f"data/{k}.json" for k in (
            "index", "llms", "rss", "events", "instagram", "youtube", "blog", "survey",
            "closing_soon", "meta", "radar", "radar_rss")},
        "radar_count": 1,
    }
    expect("pos_meta_document", meta_doc, True, "meta.json")
    expect("pos_oneOf_autodetect_meta", meta_doc, True)

    # 하위호환: v1.1 이전(competition·participants·competition_source 없음)도 통과해야 한다.
    legacy_radar = dict(radar_doc, items=[dict(_base_event(), radar_tags=["기프티콘·커피"])])
    expect("pos_legacy_radar_without_v11_fields", legacy_radar, True, "radar.json")

    def mutated(**kw: Any) -> dict:
        e = _base_event()
        e.update(kw)
        return e

    expect("neg_bad_id", [mutated(id="bad-id")], False, "events.json")
    expect("neg_bad_platform", [mutated(platform="tiktok")], False, "events.json")
    expect("neg_missing_title", [{k: v for k, v in _base_event().items() if k != "title"}], False, "events.json")
    expect("neg_js_scheme_url", [mutated(official_url="javascript:alert(1)")], False, "events.json")
    expect("neg_bad_deadline", [mutated(deadline="2026/12/31")], False, "events.json")
    expect("neg_wrong_type_total", [], False, "meta.json")  # meta 자리에 array → 실패
    expect("neg_event_as_radar", [_base_event()], False, "radar.json")
    expect("neg_radar_without_tags", [radar_doc["items"][0] | {"radar_tags": []}], False, "radar.json")
    expect("neg_meta_name", [dict(radar_doc)], False, "meta.json")
    expect("neg_boolean_as_integer", [mutated(winner_count=True)], False, "events.json")
    expect("neg_negative_participants", [mutated(participants=-1)], False, "events.json")
    expect("neg_bad_competition", [mutated(competition="1:10")], False, "events.json")
    expect("neg_unknown_document", {"foo": "bar"}, False)

    for name, ok, detail in checks:
        mark = "PASS" if ok else "FAIL"
        print(f"[{mark}] {name}" + (f"  ({detail})" if (not ok and detail) else ""))
    failed = [c for c in checks if not c[1]]
    print(f"\nself-test: {len(checks) - len(failed)}/{len(checks)} passed")
    return 0 if not failed else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="tikkle 공통 JSON API v1 스키마 검증기")
    ap.add_argument("--data-dir", default=str(DEFAULT_DATA_DIR), help="data/*.json 이 있는 디렉터리")
    ap.add_argument("--schema", default=str(DEFAULT_SCHEMA), help="api_v1.schema.json 경로")
    ap.add_argument("--self-test", action="store_true", help="검증기 픽스처 자기검증")
    ap.add_argument("--json", action="store_true", help="결과를 JSON으로 출력")
    ap.add_argument("-q", "--quiet", action="store_true", help="PASS 파일 요약만 출력")
    args = ap.parse_args(argv)

    if args.self_test:
        return self_test()

    data_dir = Path(args.data_dir)
    results = validate_data_dir(data_dir, Path(args.schema))
    summary = {name: {"ok": not errs, "errors": len(errs)} for name, errs in results.items()}
    passed = sum(1 for r in summary.values() if r["ok"])

    if args.json:
        print(json.dumps({"ok": passed == len(results), "passed": passed, "total": len(results),
                          "files": {k: {"ok": not v, "errors": v[:20]} for k, v in results.items()}},
                         ensure_ascii=False, indent=2))
    else:
        for name, errs in results.items():
            if errs:
                print(f"[FAIL] {name} ({len(errs)} errors)")
                if not args.quiet:
                    for e in errs[:10]:
                        print(f"   - {e}")
                elif errs:
                    print(f"   - {errs[0]}")
            else:
                print(f"[PASS] {name}")
        print(f"\napi_v1 schema validation: {passed}/{len(results)} files passed ({data_dir})")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
