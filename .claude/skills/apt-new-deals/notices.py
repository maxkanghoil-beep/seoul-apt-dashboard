#!/usr/bin/env python3
"""대시보드(부동산.html) 맨 위 서울·경기 청약 공고 목록을 고친다.

notices.py show                지금 목록과 마감임박·메일 미안내 공고 확인
notices.py apply 파일.json      확인한 공고를 더하거나 고치고 확인일을 오늘로 바꾼다
notices.py mark                메일 발송이 끝난 뒤, 목록의 공고를 안내한 것으로 기록

apply 파일은 공고 배열이다. 이름(name)이 같으면 고치고 없으면 더한다. 접수가 끝난 공고는 뺀다.
경기도 공고는 gu를 "경기 평택시"처럼 적는다. 송파구 공고는 "송파구"로 적어야 맨 위에 나온다.
오피스텔·민간임대는 kind를 "참고"로 적는다. 주택 건수에 넣지 않고 따로 보여준다.
파일에 없는 기존 공고는 그대로 둔다. 새 공고가 없으면 [] 를 넣는다.
마지막 줄에 JSON을 출력한다. new: 메일로 안내한 적 없는 공고, soon: 오늘·내일 마감하는 공고 (둘 다 주택만), refs: 참고 공고
"""
import json, re, sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

PAGE = Path(__file__).resolve().parents[3] / "부동산.html"
SLOT = re.compile(r'(<script id="notices" type="application/json">)(.*?)(</script>)', re.S)
KEYS = ("name", "gu", "place", "type", "size", "posted", "start", "end", "when", "cond", "src", "url", "kind")
NEED = ("name", "type", "end", "when", "src", "url")   # 나머지는 모르면 빈 값


REF = "참고"   # 오피스텔·생활숙박·도시형·(공공지원)민간임대. 주택 청약 건수와 섞지 않는다


def check(item):
    if not isinstance(item, dict):
        raise ValueError(f"공고 형식이 아닙니다: {item}")
    bad = [k for k in item if k not in KEYS] + [k for k in NEED if not item.get(k)]
    if bad:
        raise ValueError(f"{item.get('name', '이름 없음')}: 항목 확인 필요 {', '.join(bad)}")
    out = {k: str(item.get(k) or "").strip() for k in KEYS if k != "kind" or item.get(k)}
    if out.get("kind", REF) != REF:
        raise ValueError(f"{out['name']}: kind는 {REF}만 쓸 수 있습니다.")
    for k in ("posted", "start", "end"):
        if out[k] and date.fromisoformat(out[k]).isoformat() != out[k]:
            raise ValueError(f"{out['name']}: {k}는 YYYY-MM-DD로 적습니다.")
    if out["start"] > out["end"]:
        raise ValueError(f"{out['name']}: 접수 시작일이 마감일보다 늦습니다.")
    if not out["url"].startswith("https://"):
        raise ValueError(f"{out['name']}: url은 https:// 주소여야 합니다.")
    return out


def merge(data, items, today):
    old = {i["name"]: i for i in data["items"]}
    for i in map(check, items):
        old[i["name"]] = {**i, **({"mailed": old[i["name"]]["mailed"]} if old.get(i["name"], {}).get("mailed") else {})}
    return {"checked": today, "items": [i for i in old.values() if i["end"] >= today]}


def summary(data, today):
    soon = (date.fromisoformat(today) + timedelta(days=1)).isoformat()
    live = [i for i in data["items"] if i["end"] >= today and i.get("kind") != REF]
    return {"checked": data["checked"], "count": len(live), "new": [i["name"] for i in live if not i.get("mailed")],
            "soon": [i["name"] for i in live if i["end"] <= soon],
            "refs": [i["name"] for i in data["items"] if i["end"] >= today and i.get("kind") == REF]}


def save(html, data):
    body = json.dumps({"checked": data["checked"], "items": []}, ensure_ascii=False)[:-2] + "\n" + \
        ",\n".join(json.dumps(i, ensure_ascii=False) for i in data["items"]) + "\n]}"
    PAGE.write_text(SLOT.sub(lambda m: m[1] + body.replace("<", "\\u003c") + m[3], html, count=1), encoding="utf-8", newline="")


def main(argv):
    if not argv or argv[0] not in ("show", "apply", "mark") or len(argv) != (2 if argv[0] == "apply" else 1):
        sys.exit(__doc__)
    today = datetime.now(timezone(timedelta(hours=9))).date().isoformat()
    with PAGE.open(encoding="utf-8", newline="") as f:
        html = f.read()
    m = SLOT.search(html)
    if not m:
        sys.exit("부동산.html에서 청약 공고 자리를 찾지 못했습니다.")
    data = json.loads(m[2])
    if argv[0] == "apply":
        try:
            data = merge(data, json.loads(Path(argv[1]).read_text(encoding="utf-8")), today)
        except ValueError as e:
            sys.exit(f"목록을 바꾸지 않았습니다. {e}")
        save(html, data)
    elif argv[0] == "mark":
        for i in data["items"]:
            i.setdefault("mailed", today)
        save(html, data)
    else:
        for i in data["items"]:
            print(json.dumps(i, ensure_ascii=False))
    print(json.dumps(summary(data, today), ensure_ascii=False))


if __name__ == "__main__":
    main(sys.argv[1:])
