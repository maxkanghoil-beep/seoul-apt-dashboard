#!/usr/bin/env python3
"""배포된 대시보드에서 송파성원상떼빌 신규 거래를 찾아 매일 보낼 메일 본문과 파워포인트를 만든다.

신규 거래나 새 청약 공고가 없어도 항상 만들고, 변동이 없으면 맨 위에 '변동 없음'이라고 적는다.

메일에는 부동산.html(약 7.6MB)을 첨부하지 않는다. 메일 크기 제한 때문에 본문에 웹 배포 링크를 크게 넣고 PPTX만 첨부한다.

report.py check --out 폴더 [--html 파일]   신규 거래 확인, 메일 본문과 PPTX 생성
report.py mark --out 폴더                  발송이 끝난 뒤 보낸 거래로 기록
마지막 줄에 JSON을 출력한다. status: new / none / baseline / stale / not_ready
stale은 오늘 갱신된 데이터가 아닌 경우, not_ready는 거래 자료를 읽지 못한 경우(PPTX 없음)다.
"""
import argparse, html, json, re, sys, urllib.request, zipfile
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from statistics import median

sys.path.insert(0, str(Path(__file__).resolve().parent))
import notices

SITE = "https://maxkanghoil-beep.github.io/seoul-apt-dashboard/"
HTML_URL = SITE + "%EB%B6%80%EB%8F%99%EC%82%B0.html"
STATE = Path(__file__).resolve().parents[3] / "data" / "sent.json"
HISTORY = STATE.parent / "report_history.json"  # 검토 스크립트의 변경 이력, 최신순 [날짜, 내용, [장 제목에 든 말]]
FIELDS = ["type", "gu", "dong", "apt", "area", "date", "price", "rent", "floor", "cancel", "note", "year"]
# 대시보드의 단지 정보와 같은 값이다. 자동으로 갱신되지 않는다
APT_INFO = "단지 기본정보: 송파구 송파대로28길 27 (가락동 80) · 324세대, 2개동, 최고 24층 · 2006년 6월 사용승인 · 가락시장역 도보 약 6분 (K-apt 등 공개자료, 2026.12.23 확인)"
KST = timezone(timedelta(hours=9))
SALE, JEONSE = "257DE0", "F47230"
NAVY, RED = "0B4F9C", "B91C1C"  # 변동 안내·신규, 마감임박·확인 지연
MAX_ATTACH = 5_000_000  # 권장 2MB 이하, 5MB를 넘기지 않는다
INK, SUB, LINE, SOFT = "191919", "666666", "D9D9D9", "F5F6F8"


def won(v):
    e, m = divmod(round(v), 10000)
    return " ".join(x for x in (f"{e:,}억" if e else "", f"{m:,}만" if m or not e else "") if x)


amount = lambda r: f"{won(r['price'])} / {r['rent']:,}만" if r["type"] == "월세" else won(r["price"])
area = lambda r: f"{r['area']:g}㎡({round(r['area'] / 3.3058)}평)"
dot = lambda d: d.replace("-", ".")
band = lambda r: int(r["area"])
memo = lambda r: {"신규": "신규 계약", "갱신": "갱신 계약"}.get(r["note"], r["note"] or "")


def old_mark(d, today=None):
    """이틀 이상 지난 날짜에 붙이는 [구버전 · MM/DD]. 해가 다르면 연도도 쓴다."""
    today = today or datetime.now(KST).date()
    v = date.fromisoformat(d)
    return "" if (today - v).days < 2 else f" [구버전 · {v:%m/%d}]" if v.year == today.year else f" [구버전 · {v:%y/%m/%d}]"


def dday(i, today=None):
    """청약 접수까지 남은 날. 시작 전이면 접수, 시작했거나 시작일을 모르면 마감을 센다."""
    today = today or datetime.now(KST).date()
    k = "접수" if i["start"] and i["start"] > today.isoformat() else "마감"
    n = (date.fromisoformat(i["start"] if k == "접수" else i["end"]) - today).days
    return f"{k} D-{n}" if n else "오늘 마감"


FIXED = {"01-01", "03-01", "05-05", "06-06", "08-15", "10-03", "10-09", "12-25"}  # 양력 공휴일만. 설·추석과 대체공휴일은 빠진다


def countdown(items, today):
    """접수나 마감이 가까운 순서로 [공고, 다음 일정, D-Day, 그 전 평일 수, 할 일]."""
    out = []
    for i in items:
        start = bool(i["start"] and i["start"] > today.isoformat())
        d = date.fromisoformat(i["start"] if start else i["end"])
        n = (d - today).days
        free = sum(x.weekday() < 5 and f"{x:%m-%d}" not in FIXED for x in (today + timedelta(days=k) for k in range(1, n)))
        out.append((d, [i["name"], f"{d:%m.%d} {'접수 시작' if start else '마감'}", f"D-{n}" if n else "오늘", f"{free}일",
                        "지금 결정, 전화 문의할 평일 없음" if not free else "평일 안에 자격과 자금 확인" if free <= 4 else "공고문 먼저 읽기"], i))
    return sorted(out, key=lambda x: x[0])


def load(text):
    m = re.search(r'<script id="embedded" type="application/json">(.*?)</script>', text, re.S)
    data = json.loads(m[1])
    if not data or data.get("partial"):
        return None, [], ""
    rows = [dict(zip(FIELDS, r)) for r in data["rows"]]
    mine = [r for r in rows if r["dong"] == "가락동" and "성원상떼빌" in re.sub(r"\s", "", r["apt"])]
    return datetime.fromtimestamp(data["savedAt"] / 1000, KST), mine, data.get("source") or "국토교통부 실거래가"


def keyed(rows):
    """같은 조건의 거래가 여러 건이면 번호를 붙여 구분한다."""
    n, out = Counter(), {}
    for r in rows:
        k = "|".join(str(r[f]) for f in ("type", "area", "date", "price", "rent", "floor"))
        n[k] += 1
        out[f"{k}#{n[k]}"] = r
    return out


def months_ago(d, m):
    i = d.year * 12 + d.month - 1 - m
    y, mo = divmod(i, 12)
    last = (date(y + mo // 11, (mo + 1) % 12 + 1, 1) - timedelta(days=1)).day
    return date(y, mo + 1, min(d.day, last)).isoformat()


def analyse(rows, today):
    out, year = [], months_ago(today, 12)
    recent = [r for r in rows if r["date"] >= year]
    for b, t in sorted({(band(r), r["type"]) for r in rows if r["type"] != "월세"}, key=lambda x: (x[0], x[1] != "매매")):
        l = sorted((r for r in rows if band(r) == b and r["type"] == t), key=lambda r: r["date"], reverse=True)
        ago = [r["price"] for r in l[1:] if months_ago(today, 15) <= r["date"] <= months_ago(today, 9)]
        out.append({"band": b, "type": t, "last": l[0], "prev": l[1] if len(l) > 1 else None, "year": median(ago) if ago else None,
                    "top": max(l, key=lambda r: r["price"]), "n": len(l), "days": (today - date.fromisoformat(l[0]["date"])).days})
    med = lambda t, b=None: (lambda v: median(v) if v else None)([r["price"] for r in recent if r["type"] == t and b in (None, band(r))])
    pairs = [(b, med("매매", b), med("전세", b)) for b in sorted({band(r) for r in recent})]
    return {"change": out, "sale": med("매매"), "jeonse": med("전세"), "recent": recent,
            "ratio": [(b, j / s * 100) for b, s, j in pairs if s and j]}


def diff(v, base):
    if not base:
        return "–"
    d = v - base
    return "변동 없음" if not d else f"{'▲' if d > 0 else '▼'} {won(abs(d))} ({d / base * 100:+.1f}%)"


def vs_top(c):
    if c["n"] < 2:
        return "–"
    return "최고가" if c["last"]["price"] >= c["top"]["price"] else diff(c["last"]["price"], c["top"]["price"])


def headlines(status, new, cancelled, saved, notice, today):
    """메일과 파워포인트 맨 위에 쓰는 [(문장, 색)]. 확인하지 못한 것은 '변동 없음'이라고 쓰지 않는다."""
    n = f"송파성원상떼빌 신규 거래 {len(new)}건"
    if status == "not_ready":
        out = [("송파성원상떼빌 거래를 확인하지 못했습니다", RED)]
    elif status == "stale":
        out = [(f"오늘 실거래가 갱신 지연: {saved:%m월 %d일 %H:%M} 데이터 기준 " + (n if new else "신규 거래 없음"), RED)]
    elif status == "baseline":
        out = [("송파성원상떼빌 신규 거래 비교를 오늘부터 시작합니다", NAVY)]
    else:
        out = [(n if new else "송파성원상떼빌 신규 거래 변동 없음", NAVY)]
    if cancelled:
        out.append((f"송파성원상떼빌 해제된 거래 {len(cancelled)}건", RED))
    if notice is None:
        return out + [("서울·경기 청약 공고를 확인하지 못했습니다", RED)]
    fresh = f"신규 서울·경기 청약 공고 {len(notice['new'])}건" if notice["new"] else ""
    if notice["checked"] != today.isoformat():
        out.append((f"서울·경기 청약 공고 확인 지연: {dot(notice['checked'])} 확인 기준" + (f" {fresh}" if fresh else ""), RED))
    else:
        out.append((fresh or "신규 서울·경기 청약 공고 변동 없음", NAVY))
    if notice["soon"]:
        out.append((f"오늘·내일 접수 마감 서울·경기 청약 {len(notice['soon'])}건", RED))
    return out


def load_notices(page, today):
    """대시보드의 청약 공고 중 접수가 남은 것(사흘 안에 끝나면 마감임박)을 송파구, 마감임박, 신규, 접수일 순으로 준다. 읽지 못하면 None."""
    try:
        data = json.loads(notices.SLOT.search(page.read_text(encoding="utf-8"))[2])
        s = notices.summary(data, today.isoformat())
        items = [{**i, "tag": "마감임박" if i["end"] <= (today + timedelta(days=3)).isoformat() else "신규" if not i.get("mailed") else ""} for i in data["items"] if i["end"] >= today.isoformat()]
    except (OSError, ValueError, KeyError, TypeError) as e:
        print(f"청약 공고를 읽지 못함: {e}", file=sys.stderr)
        return None
    items.sort(key=lambda i: (i["gu"] != "송파구", ["마감임박", "신규", ""].index(i["tag"]), i["start"] or i["end"]))
    return {**s, "items": [i for i in items if i.get("kind") != notices.REF], "refs": [i for i in items if i.get("kind") == notices.REF]}


REFS = "참고(민간임대·오피스텔)"
APPLY, LH = "https://www.applyhome.co.kr/ai/aia/", "https://apply.lh.or.kr/lhapply/apply/wt/wrtanc/"
SH, YOUTH = "https://www.i-sh.co.kr", "https://soco.seoul.go.kr/youth/main/main.do"
NO_PICK = "금일 주변 시세 대비 특출 장점 단지 없음"
PICK = "주변 시세 대비 장점 단지"


def official(i):
    """공고 링크 (주소, 상세|목록). 공식 기관 주소만 쓰고, 기사나 다른 주소면 담당 기관의 목록으로 바꾼다."""
    u = i["url"]
    if re.match(re.escape(APPLY) + r"select\w*Detail(View)?\.do\?.*houseManageNo=\d", u) or re.match(re.escape(LH) + r"selectWrtancInfo\.do\?.*panId=\d", u) \
            or re.match(r"https://soco\.seoul\.go\.kr/\S*boardId=\d", u):
        return u, "상세"
    if u.startswith((APPLY, LH, SH, "https://soco.seoul.go.kr/")):
        return u, "목록"
    t = i["type"] + i["name"]
    return (SH if "SH" in t else LH + "selectWrtancList.do?mi=1026" if "LH" in t else YOUTH if "청년" in t + i["cond"] else APPLY + "selectAPTLttotPblancListView.do"), "목록"


def notice_cell(i, name=None):
    """청약 표의 공고명 칸 (글자, 색, 주소). 목록으로 가는 링크에는 (목록)을 붙인다."""
    u, k = official(i)
    return badge(i) + (name or i["name"]) + (" (목록)" if k == "목록" else ""), RED if i["tag"] == "마감임박" else NAVY, u


def link_count(path):
    """PPTX 청약 표의 (행 수, 공고명에 링크가 걸린 행 수, 상세 수, 목록 수, D-Day 행 수, D-Day 링크 수)."""
    from pptx import Presentation
    n = [0] * 6
    for sl in Presentation(path).slides:
        t = sl.shapes.title.text_frame.text
        k = 0 if t.startswith(("진행 중인 서울·경기 청약", REFS)) else 4 if t.startswith("D-Day") else None
        for sh in sl.shapes if k is not None else ():
            for r in list(sh.table.rows)[1:] if sh.has_table else ():
                runs = [x for p in r.cells[0].text_frame.paragraphs for x in p.runs]
                ok = bool(runs) and all(x.hyperlink.address for x in runs)
                n[k] += 1
                n[k + 1] += ok
                if k == 0 and ok:
                    n[3 if r.cells[0].text.endswith("(목록)") else 2] += 1
    return n
total = lambda n: f"주택 {len(n['items'])}건 + 참고 {len(n['refs'])}건"
badge = lambda i: ("[참고] " if i.get("kind") == notices.REF else "") + (f"[{i['tag']}] " if i["tag"] else "")


def brief(status, new, cancelled, saved, notice, today):
    """메일과 파워포인트 첫머리의 3초 결론. {lines: [(제목, 문장)] 3줄, todo: 할 일 3가지, songpa, tomorrow: [(문장, 색)]}"""
    tops = headlines(status, new, cancelled, saved, notice, today)
    ok_deal, ok_notice = status in ("new", "none"), notice is not None and notice["checked"] == today.isoformat()
    items, tom = notice["items"] if notice else [], (today + timedelta(days=1)).isoformat()
    names = lambda l: ", ".join(i["name"] for i in l) if len(l) < 3 else f"{l[0]['name']} 외 {len(l) - 1}건"
    ends, starts = [i for i in items if i["end"] == tom], [i for i in items if i["start"] == tom]
    # ② 직전 리포트 뒤로 달라진 점. 확인하지 못한 쪽은 변동이 없다고 쓰지 않는다
    diffs = [t for t in (f"신규 신고 거래 {len(new)}건" if new else "", f"해제된 거래 {len(cancelled)}건" if cancelled else "",
                         f"신규 청약 {len(notice['new'])}건" if notice and notice["new"] else "") if t]
    if status == "baseline":
        diffs.append("거래 비교는 오늘부터 시작")
    missed = [t for t, ok in (("거래", ok_deal or status == "baseline"), ("청약", ok_notice)) if not ok]
    if missed:
        diffs.append(f"{'·'.join(missed)}은 오늘 자료로 확인하지 못함")
    later = sorted((i for i in items if i["start"] > tom), key=lambda i: i["start"])
    todo = [f"내일 마감 {len(ends)}건 신청 여부 결정: {names(ends)}" if ends else "내일 마감하는 공고 없음",
            f"내일 접수 시작 {len(starts)}건 공고문 확인: {names(starts)}" if starts
            else f"다음 접수 준비: {dot(later[0]['start'])[5:]} {names([i for i in later if i['start'] == later[0]['start']])}" if later else "접수 시작이 예정된 공고 없음",
            "대시보드에서 새 거래와 청약 원문 링크 확인"]
    if not ok_notice:
        todo[0] = "청약홈에서 마감 일정 직접 확인" + (f" (지난 확인 기준 내일 마감 {len(ends)}건)" if ends else "")
    sp = [i for i in items if i["gu"] == "송파구"]
    unknown = sum(not i["gu"] for i in items)
    songpa = "송파구 우선: 청약 공고를 확인하지 못했습니다" if notice is None else \
        f"송파구 우선: 송파구 공고 {len(sp)}건" + (f" (신규 {sum(i['name'] in notice['new'] for i in sp)}, 마감임박 {sum(i['name'] in notice['soon'] for i in sp)}) {names(sp)}" if sp else "") + \
        (f" · 구 표시가 없는 공고 {unknown}건은 원문 확인" if unknown else "")
    refs = notice["refs"] if notice else []
    ends, starts, items = ends + [i for i in refs if i["end"] == tom], starts + [i for i in refs if i["start"] == tom], items + refs
    tomorrow = [(("[참고] " if i in refs else "") + f"[{'접수 시작·마감' if i in starts and i in ends else '마감' if i in ends else '접수 시작'}] {i['name']} ({where(i)}) {i['when']}", RED if i in ends else NAVY)
                for i in items if i in ends or i in starts]
    if not tomorrow:
        tomorrow = [("청약 공고를 확인하지 못했습니다", RED) if notice is None else ("내일 접수를 시작하거나 마감하는 서울·경기 공고 없음", NAVY)]
    first = [t for t, _ in tops if "해제된" not in t and "접수 마감" not in t]
    return {"lines": [("오늘 결론", " · ".join(first)), ("직전 대비", " · ".join(diffs) or "변동 없음"), ("내일 할 일", "")], "todo": todo,
            "songpa": songpa, "tomorrow": tomorrow, "date": tom, "delayed": not (ok_deal or status == "baseline") or not ok_notice}


where = lambda i: " ".join(x for x in (i["gu"], i["place"]) if x) or "미확인"


GENIUS, IDEAS = "천재적 사고 공식(2개 혼합 분석)", "청약·매매·전세 실행 아이디어"
CAUTION = "공식에 넣은 점수는 판단값이며 가격 예측이 아닙니다. 계약과 신청 전에는 공고문과 전문가 확인이 필요합니다."


def load_extra(path):
    """그날 쓴 분석을 읽는다. 분석 1,500자, 아이디어 10개와 3,000자를 채우지 못하면 멈춘다."""
    x = json.loads(path.read_text(encoding="utf-8"))
    n, m = sum(len(p) for a in x["analysis"] for p in a["paras"]), sum(len(t) for i in x["ideas"] for t in i[1:])
    if not x.get("sources") or not any("반대 시나리오" in p for a in x["analysis"] for p in a["paras"]):
        sys.exit("출처(sources)와 반대 시나리오가 필요합니다.")
    for p in x.get("picks", []):
        if len(p["compare"][1]) < 3 or not all(p.get(k) for k in ("name", "tag", "cost", "merits", "cons", "qualify", "basis")):
            sys.exit(f"시세 비교 단지에는 공고와 비교 단지 2곳 이상, 비용·장점·주의점·일정·비교 근거가 필요합니다: {p['name']}")
    if len(x["analysis"]) < 5 or n < 1500 or len(x["ideas"]) < 10 or m < 3000:
        sys.exit(f"분석이 기준보다 짧습니다: 분석 {len(x['analysis'])}장 {n}자, 아이디어 {len(x['ideas'])}개 {m}자")
    return x


def make_mail(new, cancelled, a, saved, first, source, tops=(), notice=None, head=None, extra=None):
    e = html.escape
    # 칸이 (문장, 색) 이면 굵은 색 글자로 쓴다
    cell = lambda c: f'<b style="color:#{c[1]}">{e(c[0])}</b>' if isinstance(c, tuple) else e(c)
    table = lambda head, body: ('<table border="1" cellpadding="8" style="border-collapse:collapse;border-color:#ddd;font-size:15px;color:#191919;text-align:left"><tr>' + "".join(f"<th>{e(h)}</th>" for h in head) + "</tr>"
                                + "".join("<tr>" + "".join(f"<td>{cell(c)}</td>" for c in r) + "</tr>" for r in body) + "</table>")
    deals = lambda l: table(["계약일", "유형", "면적", "층", "금액", "비고"], [[dot(r["date"]), r["type"], area(r), f"{r['floor']}층", amount(r), memo(r)] for r in l])
    h3 = lambda s: f'<p style="font-size:18px;margin:24px 0 8px"><b>{e(s)}</b></p>'
    p = []
    if head:
        row = lambda n, t: f'<p style="margin:0 0 8px"><b style="color:#{NAVY}">{n}</b> {t}</p>'
        ls = head["lines"]
        p.append(f'<div style="border:2px solid #{NAVY};border-radius:8px;padding:14px 16px;font-size:17px;line-height:1.5;color:#191919"><p style="margin:0 0 8px;font-size:19px;color:#{NAVY}"><b>3초 결론</b></p>'
                 + row("① 오늘 결론:", f'<b style="color:#{RED if head["delayed"] else NAVY}">{e(ls[0][1])}</b>') + row("② 직전 대비:", e(ls[1][1]))
                 + row("③ 내일 할 일:", "".join(f"<br>({i}) {e(t)}" for i, t in enumerate(head["todo"], 1))) + "</div>")
        p.append(f'<p style="font-size:17px;margin:14px 0;color:#{NAVY}"><b>{e(head["songpa"])}</b></p>')
        p.append(f'<div style="border:1px solid #{NAVY};border-radius:8px;padding:12px 16px;margin:0 0 20px;font-size:15px;line-height:1.5"><p style="margin:0 0 6px;font-size:16px;color:#{NAVY}"><b>내일 공고 예고 (D-1, {dot(head["date"])})</b></p>'
                 + "".join(f'<p style="margin:0 0 4px;color:#{c}"><b>{e(t)}</b></p>' for t, c in head["tomorrow"]) + "</div>")
    p += [f'<p style="font-size:19px;margin:0 0 6px;color:#{c}"><b>{e(s)}</b></p>' for s, c in tops]
    p.append(f'<p style="font-size:22px;margin:16px 0"><a href="{SITE}" style="color:#{NAVY}"><b>▶ 대시보드 열기</b></a><br><a href="{SITE}" style="font-size:15px;color:#{NAVY}">{SITE}</a></p>')
    if notice:
        p.append(h3(f"진행 중인 서울·경기 청약: {total(notice)}"))
        lines = lambda l: table(["공고", "위치", "유형", "규모", "접수", "핵심 조건", "확인"], [[(badge(i) + i["name"], c := RED if i["tag"] == "마감임박" else NAVY), where(i), i["type"], i["size"] or "미확인", (f"{i['when']} ({dday(i)})", c), i["cond"] or "공고문 확인", i["src"]] for i in l])
        p.append(lines(notice["items"]) if notice["items"] else "<p>접수가 남은 주택 공고가 없습니다.</p>")
        if notice["refs"]:
            p += [h3(f"{REFS} {len(notice['refs'])}건"), lines(notice["refs"]), "<p>아파트 청약과 조건이 다른 공고라 주택 건수에 넣지 않았습니다.</p>"]
        p.append(f"<p>{dot(notice['checked'])} 확인. 신청 전에 공고문을 꼭 확인하세요. 원문 링크는 대시보드에 있습니다.</p>")
    if extra:
        p.append(h3(PICK))
        if not extra.get("picks"):
            p.append(f"<p>{NO_PICK}</p>")
        for x in extra.get("picks", []):
            p.append(f'<p style="font-size:16px;margin:14px 0 6px;color:#{NAVY}"><b>[{e(x["tag"])}] {e(x["name"])}</b></p>' + table(*x["compare"]) + f'<p style="line-height:1.6">{e(x["cons"])}</p>')
        if extra.get("market"):
            p += [h3("시장 배경"), table(["항목", "내용"], extra["market"]), f'<p style="font-size:13px;color:#444">{e(extra["market_src"])} <a href="{e(extra["market_url"])}" style="color:#{NAVY}">기사</a></p>']
        p += [h3(GENIUS), f"<p>사용한 공식: <b>{e(extra['formulas'])}</b></p>"]
        for x in extra["analysis"]:
            p.append(f'<p style="font-size:16px;margin:18px 0 6px;color:#{NAVY}"><b>{e(x["title"])}</b></p>')
            if x.get("table"):
                p.append(table(*x["table"]))
            p += [f'<p style="line-height:1.6;margin:8px 0">{e(t)}</p>' for t in x["paras"]]
        if extra.get("rr"):
            p += [h3("R:R 의사결정표"), table(*extra["rr"]), "<p>보상과 위험은 1~10 판단값이고, R:R은 보상 ÷ 위험입니다.</p>"]
        p.append(h3(f"{IDEAS} {len(extra['ideas'])}가지"))
        for i, (g, t, why, do, chk) in enumerate(extra["ideas"], 1):
            p.append(f'<p style="line-height:1.6;margin:0 0 14px"><b style="font-size:16px;color:#{NAVY}">{i}. [{e(g)}] {e(t)}</b><br><b>근거</b> {e(why)}<br><b>실행</b> {e(do)}<br><b>확인</b> {e(chk)}</p>')
        p.append(f"<p>{CAUTION}</p>")
    if a:
        if new:
            p += [h3("새로 신고된 거래"), deals(new[:30])]
            if len(new) > 30:
                p.append(f"<p>나머지 {len(new) - 30}건은 대시보드에서 볼 수 있습니다.</p>")
        hit = {(band(r), r["type"]) for r in new}
        ch = [c for c in a["change"] if (c["band"], c["type"]) in hit]
        if ch:
            p += [h3("해당 면적의 가격 변화"),
                  table(["면적", "최근 거래", "직전 대비", "1년 전 대비", "최고가 대비"], [[f"{c['band']}㎡대 {c['type']}", f"{won(c['last']['price'])} ({dot(c['last']['date'])}){old_mark(c['last']['date'])}", diff(c["last"]["price"], c["prev"] and c["prev"]["price"]), diff(c["last"]["price"], c["year"]), vs_top(c)] for c in ch])]
        if cancelled:
            p.append("<p><b>해제된 거래:</b> " + e(", ".join(f"{dot(r['date'])} {r['type']} {area(r)} {amount(r)}" for r in cancelled)) + "</p>")
        p.append("<p>첨부: 부동산 리포트 파워포인트(PPTX)와 검토 스크립트(TXT). 대시보드 HTML은 파일 크기(약 7.6MB) 때문에 첨부하지 않으니 위의 웹 링크로 보세요.</p>")
        p.append(f'<p style="color:#444;font-size:13px">실거래가 출처: {e(source)}, {saved:%Y-%m-%d %H:%M} KST 수신. 최고가는 {first} 이후 신고된 거래 기준이며 해제 거래는 제외했습니다. 1년 전 가격은 1년 전 오늘의 앞뒤 3개월 중위가입니다.</p>')
    return "\n".join(p)


def make_pptx(path, new, a, rows, saved, first, source, tops=(), notice=None, head=None, extra=None):
    from lxml import etree
    from pptx import Presentation
    from pptx.chart.data import CategoryChartData
    from pptx.dml.color import RGBColor
    from pptx.enum.chart import XL_CHART_TYPE, XL_LABEL_POSITION, XL_LEGEND_POSITION
    from pptx.enum.shapes import MSO_SHAPE
    from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
    from pptx.oxml.ns import qn
    from pptx.util import Inches as I, Pt

    rgb = RGBColor.from_string
    stamp = f"{saved:%Y-%m-%d %H:%M} KST 수신"
    prs = Presentation()
    prs.slide_width, prs.slide_height = I(13.333), I(7.5)
    # 테마 글꼴을 맑은 고딕으로
    master = prs.slide_master
    theme = next(r.target_part for r in master.part.rels.values() if r.reltype.endswith("/theme"))
    t = etree.fromstring(theme.blob)
    ns = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
    for f in t.iter(ns + "majorFont", ns + "minorFont"):
        for tag in ("latin", "ea"):
            f.find(ns + tag).set("typeface", "Malgun Gothic")
    for h in t.iter(ns + "hlink", ns + "folHlink"):  # 링크 글자도 지정한 남색으로
        for c in list(h):
            h.remove(c)
        etree.SubElement(h, ns + "srgbClr", val=NAVY)
    theme._blob = etree.tostring(t, xml_declaration=True, encoding="UTF-8", standalone=True)
    layout = prs.slide_layouts[5]  # 제목만
    for ph in list(layout.placeholders):
        if ph.placeholder_format.type != 1 and ph.placeholder_format.idx != 0:
            ph._element.getparent().remove(ph._element)
    lt = layout.placeholders[0]
    lt.left, lt.top, lt.width, lt.height = I(.6), I(.4), I(12.1), I(.9)

    def text(sl, x, y, w, h, s, size=14, bold=False, color=INK, align=None):
        tf = sl.shapes.add_textbox(I(x), I(y), I(w), I(h)).text_frame
        tf.word_wrap = True
        tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
        r = tf.paragraphs[0].add_run()
        r.text, r.font.size, r.font.bold, r.font.color.rgb = s, Pt(size), bold, rgb(color)
        if align:
            tf.paragraphs[0].alignment = align

    def link(sl, x, y, w, h, s, url, size=13):
        """클릭 가능한 하이퍼링크 글자(오른쪽 정렬)."""
        tf = sl.shapes.add_textbox(I(x), I(y), I(w), I(h)).text_frame
        tf.word_wrap = True
        tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
        p = tf.paragraphs[0]
        p.alignment = PP_ALIGN.RIGHT
        r = p.add_run()
        r.text, r.font.size, r.font.bold, r.font.color.rgb = s, Pt(size), True, rgb(NAVY)
        r.font.underline = True
        r.hyperlink.address = url

    def slide(title, note):
        sl = prs.slides.add_slide(layout)
        tf = sl.shapes.title.text_frame
        tf.vertical_anchor, tf.word_wrap = MSO_ANCHOR.MIDDLE, True
        tf.margin_left = 0
        p = tf.paragraphs[0]
        p.alignment = PP_ALIGN.LEFT
        r = p.add_run()
        r.text, r.font.size, r.font.bold, r.font.color.rgb = title, Pt(30), True, rgb(INK)
        text(sl, .6, 6.95, 11.4, .3, note if "수신" in note else f"{note} · {stamp}", 11, color=SUB)
        return sl

    def chapter(no, title, sub):
        sl = slide(f"{no} {title}", sub)
        b = sl.shapes.add_shape(MSO_SHAPE.RECTANGLE, I(.6), I(1.3), I(1.6), I(.08))
        b.fill.solid(); b.fill.fore_color.rgb = rgb(NAVY); b.line.fill.background(); b.shadow.inherit = False
        return sl

    def cards(sl, y, l):
        w = 12.1 / len(l)
        for i, (n, v, c, sub) in enumerate(l):
            b = sl.shapes.add_shape(MSO_SHAPE.RECTANGLE, I(.6 + i * w), I(y), I(w - .15), I(1.75))
            b.fill.solid(); b.fill.fore_color.rgb = rgb(SOFT); b.line.fill.background(); b.shadow.inherit = False
            text(sl, .75 + i * w, y + .15, w - .4, .3, n, 13, color=SUB)
            text(sl, .75 + i * w, y + .55, w - .4, .5, v, 20, True, c)
            text(sl, .75 + i * w, y + 1.3, w - .4, .3, sub, 11, color=SUB)

    def table(sl, y, widths, head, body, size=14, rh=.42):
        g = sl.shapes.add_table(len(body) + 1, len(head), I(.6), I(y), I(sum(widths)), I(rh * (len(body) + 1)))
        g._element.graphic.graphicData.tbl.tblPr.find(qn("a:tableStyleId")).text = "{2D5ABB26-0587-4C30-8999-92F81FD0307C}"
        tb = g.table
        for i, w in enumerate(widths):
            tb.columns[i].width = I(w)
        for i, row in enumerate([head] + body):
            tb.rows[i].height = I(rh)
            for j, s in enumerate(row):
                c = tb.cell(i, j)
                c.vertical_anchor = MSO_ANCHOR.MIDDLE
                c.margin_top = c.margin_bottom = I(.03)
                if i == 0:
                    c.fill.solid(); c.fill.fore_color.rgb = rgb(SOFT)
                r = c.text_frame.paragraphs[0].add_run()
                s, col, url = (*s, None)[:3] if isinstance(s, tuple) else (s, None, None)  # (문장, 색[, 주소])이면 굵은 색 글자
                if url and url.startswith("https://"):
                    r.hyperlink.address, r.font.underline = url, True
                r.text, r.font.size, r.font.bold, r.font.color.rgb = s, Pt(size), i == 0 or bool(col), rgb(col or (SUB if i == 0 else INK))
                pr = c._tc.get_or_add_tcPr()
                ln = etree.SubElement(pr, qn("a:lnB"), w="6350")
                etree.SubElement(etree.SubElement(ln, qn("a:solidFill")), qn("a:srgbClr"), val=LINE)
                fills = [x for x in pr if x.tag == qn("a:solidFill")]
                for x in fills:
                    pr.remove(x); pr.append(x)  # 스키마 순서: 테두리 다음 채우기

    src = f"출처: {source}, {stamp} · 해제 거래 제외"
    def box(sl, y, h, fill):
        b = sl.shapes.add_shape(MSO_SHAPE.RECTANGLE, I(.6), I(y), I(12.1), I(h))
        b.fill.solid(); b.fill.fore_color.rgb = rgb(fill); b.line.color.rgb = rgb(NAVY); b.line.width = Pt(1.5); b.shadow.inherit = False

    # 1장. 3초 결론, 송파구 우선, 내일 공고 예고
    if head:
        s = slide("3초 결론", f"거래 {stamp}" + (f" · 청약 {dot(notice['checked'])} 확인" if notice else "") + " · 직전 대비는 마지막으로 보낸 리포트 기준")
        box(s, 1.35, 2.75, "EEF4FB")
        ls = head["lines"]
        for i, (n, t, c) in enumerate([("① 오늘 결론", ls[0][1], RED if head["delayed"] else NAVY), ("② 직전 대비", ls[1][1], INK), ("③ 내일 할 일", "", INK)]):
            text(s, .85, 1.52 + i * .55, 1.7, .35, n, 17, True, NAVY)
            text(s, 2.6, 1.52 + i * .55, 9.9, .35, t, 17, i == 0, c)
        for i, t in enumerate(head["todo"]):
            text(s, 2.6, 2.62 + i * .46, 9.9, .35, f"({i + 1}) {t}", 14)
        text(s, .6, 4.3, 12.1, .35, head["songpa"], 17, True, NAVY)
        box(s, 4.85, 1.95, "FFFFFF")
        text(s, .85, 4.97, 11.6, .3, f"내일 공고 예고 (D-1, {dot(head['date'])})", 15, True, NAVY)
        l = head["tomorrow"]
        for i, (t, c) in enumerate(l if len(l) <= 5 else l[:4] + [(f"외 {len(l) - 4}건은 다음 장의 표와 메일 참고", NAVY)]):
            text(s, .85, 5.3 + i * .29, 11.6, .28, t, 12, True, c)
        # 표지 1페이지 오른쪽 위에 공개 대시보드 링크(클릭 가능한 하이퍼링크)
        link(s, 3.6, .62, 9.1, .45, f"대시보드: {SITE}", SITE)
    med = {t: max((x["date"] for x in a["recent"] if x["type"] == t), default="") for t in ("매매", "전세")}
    mark = lambda t: old_mark(med[t]).strip() if med[t] else ""
    s = chapter("01", "SUMMARY · 서울·경기 청약", "중위가와 전세가율은 최근 1년 기준, 배지는 가장 최근 계약일")
    rt = sum(x[1] for x in a["ratio"]) / len(a["ratio"]) if a["ratio"] else None
    cards(s, 1.8, [("신규 거래", f"{len(new)}건", NAVY, "송파성원상떼빌"),
                   ("신규 청약", f"{len(notice['new'])}건" if notice else "미확인", NAVY if notice else RED, total(notice) if notice else "청약홈 확인 필요"),
                   ("매매 중위가", won(a["sale"]) if a["sale"] else "–", INK, mark("매매")), ("전세 중위가", won(a["jeonse"]) if a["jeonse"] else "–", INK, mark("전세")),
                   ("전세가율", f"{rt:.1f}%" if rt else "–", INK, "면적별 평균")])
    for i, (t, c) in enumerate(tops):
        text(s, .6, 4.1 + i * .5, 12.1, .4, t, 20, True, c)
    # 변동 안내와 진행 중인 서울·경기 청약
    if notice is None and head:
        s = slide("진행 중인 서울·경기 청약", "청약홈에서 직접 확인해 주세요")
        text(s, .6, 1.5, 12.1, .4, "서울·경기 청약 공고를 확인하지 못했습니다", 18, True, RED)
    if notice:
        items = notice["items"]
        for k in range(0, max(len(items), 1), 7):
            s = slide(f"진행 중인 서울·경기 청약: 주택 {len(items)}건" + (f" ({k // 7 + 1}/{-(-len(items) // 7)})" if len(items) > 7 else ""), f"{dot(notice['checked'])} 확인 · 신청 전에 공고문 확인 필요")
            y = 1.3
            for t, c in tops if k == 0 else ():
                text(s, .6, y, 12.1, .3, t, 15, True, c)
                y += .3
            grid = lambda y, l: table(s, y, [2.7, 1.9, 1.6, 1.6, 2.1, 2.2], ["공고", "위치", "유형", "규모", "접수", "핵심 조건"],
                      [[(*notice_cell(i)[:1], c := RED if i["tag"] == "마감임박" else NAVY, official(i)[0]), where(i), i["type"], i["size"] or "미확인", (f"{i['when']} ({dday(i)})", c),
                        (i["cond"] or "공고문 확인") + (" · 원문 미확인" if "미확인" in i["src"] else "")] for i in l], 11, .55)
            if items:
                grid(y + .1, items[k:k + 7])
        for k in range(0, len(notice["refs"]), 7):
            s = slide(f"{REFS} {len(notice['refs'])}건" + (f" ({k // 7 + 1}/{-(-len(notice['refs']) // 7)})" if len(notice["refs"]) > 7 else ""), f"{dot(notice['checked'])} 확인 · 아파트 청약과 조건이 달라 주택 건수에 넣지 않음")
            grid(1.4, notice["refs"][k:k + 7])
        items = items + notice["refs"]
        if items:
            s = slide("D-Day 카운터: 가까운 일정부터", f"{dot(notice['checked'])} 확인 · 평일 수는 내일부터 전날까지, 양력 공휴일 제외")
            table(s, 1.4, [4.2, 1.9, 1.1, 1.3, 3.6], ["공고", "다음 일정", "D-Day", "그 전 평일", "할 일"],
                  [[notice_cell(i, v[0]), v[1], (v[2], RED if i["tag"] == "마감임박" else NAVY), *v[3:]] for _, v, i in countdown(items, datetime.now(KST).date())[:11]], 12, .45)
        # 주변 시세와 직접 비교해 장점이 확인된 단지
        for x in (extra or {}).get("picks", []):
            i = next((i for i in items if i["name"] == x["name"]), None)
            if not i:
                sys.exit(f"시세 비교 단지가 청약 목록에 없습니다: {x['name']}")
            u, k = official(i)
            s = slide(f"[{x['tag']}] {i['name']}", f"{PICK} · {x['basis']}")
            table(s, 1.3, [5.2, 6.9], ["공고 (누르면 열림)", "위치 · 유형 · 규모"], [[(i["name"] + (" (목록)" if k == "목록" else ""), NAVY, u), " · ".join(t for t in (where(i), i["type"], i["size"] or "규모 미확인") if t)]], 13, .4)
            h, l = x["compare"]
            table(s, 2.3, [12.1 / len(h)] * len(h), h, l, 12, .38)
            y = 2.3 + .38 * (len(l) + 1) + .15
            for t, v in (("실부담 총액", x["cost"]), ("핵심 장점", x["merits"]), ("반대 시나리오", x["cons"]), ("자격·일정", f"{x['qualify']} ({dday(i)})")):
                text(s, .6, y, 1.6, .3, t, 13, True, RED if t == "반대 시나리오" else NAVY)
                text(s, 2.2, y, 10.5, .7, v, 13)
                y += .25 * -(-len(v) // 60) + .1
            if y > 6.95:
                sys.exit(f"글이 장 아래로 넘칩니다: {x['name']}")
    # 단지 요약
    s = chapter("02", "DEEP DIVE · 송파성원상떼빌", "실거래 요약부터 혼합 분석까지")
    cards(s, 1.8, [(f"{c['band']}㎡대 {c['type']}", won(c["last"]["price"]), INK, (dot(c["last"]["date"]) + old_mark(c["last"]["date"]))) for c in sorted(a["change"], key=lambda c: c["days"])[:4]])
    text(s, .6, 4.1, 12.1, .8, "가장 최근에 계약된 네 가지 면적·유형입니다. 이틀 이상 지난 거래에는 [구버전 · 날짜]를 붙였습니다. 틀린 값이 아니라 오늘 가격이 아니라는 뜻입니다.", 16)
    s = slide(f"송파성원상떼빌, 새로 신고된 거래 {len(new)}건" if new else "송파성원상떼빌 요약", src + " · 중위가와 전세가율은 최근 1년 기준")
    ratio = sum(x[1] for x in a["ratio"]) / len(a["ratio"]) if a["ratio"] else None
    for i, (l, v) in enumerate([("매매 중위가", won(a["sale"]) if a["sale"] else "–"), ("전세 중위가", won(a["jeonse"]) if a["jeonse"] else "–"), ("전세가율 (면적별 평균)", f"{ratio:.1f}%" if ratio else "–")]):
        x = .6 + i * 4.1
        b = s.shapes.add_shape(MSO_SHAPE.RECTANGLE, I(x), I(1.5), I(3.9), I(1.35))
        b.fill.solid(); b.fill.fore_color.rgb = rgb(SOFT); b.line.fill.background(); b.shadow.inherit = False
        text(s, x + .25, 1.68, 3.4, .3, l, 14, color=SUB)
        text(s, x + .25, 2.03, 3.4, .6, v, 28, True)
    if not new:
        t, c = tops[0] if tops else ("송파성원상떼빌 신규 거래 변동 없음", NAVY)
        text(s, .6, 3.3, 12.1, .5, t, 22, True, c)
    text(s, .6, 6.35, 12.1, .5, APT_INFO, 12)
    if new:
        text(s, .6, 3.15, 8, .35, "신규 거래" + (f" (최근 {6}건, 전체는 메일과 대시보드 참고)" if len(new) > 6 else ""), 16, True)
        table(s, 3.6, [1.8, 1.3, 2.6, 1.2, 3.2, 2.0], ["계약일", "유형", "전용면적", "층", "금액", "비고"], [[dot(r["date"]), r["type"], area(r), f"{r['floor']}층", amount(r), memo(r)] for r in new[:6]])
    # 가격 변화: 신규 거래가 있는 면적을 먼저
    hit = {(band(r), r["type"]) for r in new}
    ch = sorted(a["change"], key=lambda c: ((c["band"], c["type"]) not in hit, c["days"]))[:10]
    s = slide("오늘 기준, 최근 거래는 이렇게 달라졌습니다", f"{src} · 최고가는 {first} 이후 기준" + (" · 최근 거래가 있는 10개 항목" if len(a["change"]) > 10 else ""))
    table(s, 1.5, [1.6, 4.0, 2.2, 2.2, 2.1], ["면적·유형", "최근 거래", "직전 거래 대비", "1년 전 대비", "최고가 대비"],
          [[f"{c['band']}㎡대 {c['type']}", f"{won(c['last']['price'])} ({c['days']}일 전){old_mark(c['last']['date'])}", diff(c["last"]["price"], c["prev"] and c["prev"]["price"]), diff(c["last"]["price"], c["year"]), vs_top(c)] for c in ch], 13, .45)
    # 면적별 추이
    y0 = months_ago(datetime.now(KST).date(), 36)
    span = [r for r in rows if r["date"] >= y0 and r["type"] != "월세"]
    top = sorted(b for b, _ in Counter(band(r) for r in span).most_common(4))
    if top:
        q = lambda d: (int(d[:4]) * 4 + (int(d[5:7]) - 1) // 3)
        qs = range(q(y0), q(datetime.now(KST).date().isoformat()) + 1)
        s = slide("면적별 매매가와 전세가, 최근 3년", src + " · 분기별 중위가(억원), 거래가 많은 " + f"{len(top)}개 면적")
        vals = {(b, t, k): median(v) / 10000 for b in top for t in ("매매", "전세") for k in qs if (v := [r["price"] for r in span if band(r) == b and r["type"] == t and q(r["date"]) == k])}
        lo, hi = int(min(vals.values()) // 5 * 5), int(-(-max(vals.values()) // 5) * 5)
        for i, b in enumerate(top):
            x, y = .6 + (i % 2) * 6.2, 1.4 + (i // 2) * 2.75
            text(s, x, y, 5, .3, f"{b}㎡대", 14, True)
            cd = CategoryChartData(number_format="0.0")
            cd.categories = [f"{k // 4 % 100}.{k % 4 + 1}분기" for k in qs]
            for t in ("매매", "전세"):
                cd.add_series(t, [vals.get((b, t, k)) for k in qs])
            c = s.shapes.add_chart(XL_CHART_TYPE.LINE_MARKERS, I(x), I(y + .3), I(5.9), I(2.4), cd).chart
            c.font.size, c.font.color.rgb = Pt(11), rgb(SUB)
            c.has_title = False
            c.has_legend, c.legend.position, c.legend.include_in_layout = True, XL_LEGEND_POSITION.TOP, False
            va, ca = c.value_axis, c.category_axis
            va.minimum_scale, va.maximum_scale, va.major_unit = lo, max(hi, lo + 5), 5
            va.tick_labels.number_format, va.tick_labels.number_format_is_linked = '0"억"', False
            va.major_gridlines.format.line.color.rgb = rgb(LINE)
            va.format.line.fill.background(); ca.format.line.color.rgb = rgb(LINE)
            skip = etree.SubElement(ca._element, qn("c:tickLblSkip"), val="4")
            ca._element.find(qn("c:noMultiLvlLbl")).addprevious(skip)
            etree.SubElement(c._chartSpace.chart, qn("c:dispBlanksAs"), val="span") if c._chartSpace.chart.find(qn("c:dispBlanksAs")) is None else c._chartSpace.chart.find(qn("c:dispBlanksAs")).set("val", "span")
            for ser, col in zip(c.plots[0].series, (SALE, JEONSE)):
                ser.smooth = False
                ser.format.line.width, ser.format.line.color.rgb = Pt(2), rgb(col)
                ser.marker.style, ser.marker.size = 8, 6
                ser.marker.format.fill.solid(); ser.marker.format.fill.fore_color.rgb = rgb(col)
                ser.marker.format.line.color.rgb = rgb("FFFFFF")
    # 전세가율
    if a["ratio"]:
        l = a["ratio"][-10:] if len(a["ratio"]) > 10 else a["ratio"]
        hi = max(l, key=lambda x: x[1])
        s = slide(f"전세가율은 {hi[0]}㎡대가 {hi[1]:.1f}%로 가장 높습니다" if len(l) > 1 else f"{hi[0]}㎡대 전세가율은 {hi[1]:.1f}%입니다", src + f" · 최근 1년 중위가끼리 비교, 최근 계약 매매{old_mark(med['매매']) or ' ' + med['매매']} 전세{old_mark(med['전세']) or ' ' + med['전세']}")
        cd = CategoryChartData(number_format='0.0"%"')
        cd.categories = [f"{b}㎡대" for b, _ in l]
        cd.add_series("전세가율", [round(v, 1) for _, v in l])
        c = s.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, I(.6), I(1.5), I(12.1), I(5.2), cd).chart
        c.has_legend = c.has_title = False
        c.font.size, c.font.color.rgb = Pt(14), rgb(SUB)
        c.value_axis.visible = c.value_axis.has_major_gridlines = False
        c.value_axis.minimum_scale = 0
        c.category_axis.format.line.color.rgb = rgb(LINE)
        pl = c.plots[0]
        pl.gap_width = 150
        pl.series[0].format.fill.solid(); pl.series[0].format.fill.fore_color.rgb = rgb(SALE)
        pl.has_data_labels = True
        pl.data_labels.show_value, pl.data_labels.position = True, XL_LABEL_POSITION.OUTSIDE_END
        pl.data_labels.font.size, pl.data_labels.font.bold, pl.data_labels.font.color.rgb = Pt(16), True, rgb(INK)
    # 최근 거래
    l = sorted(rows, key=lambda r: r["date"], reverse=True)[:11]
    s = slide("최근 계약된 거래", src + " · 신고 기한 때문에 최근 거래는 아직 빠져 있을 수 있음")
    table(s, 1.5, [3.3, 1.1, 2.3, 1.0, 2.6, 1.8], ["계약일", "유형", "전용면적", "층", "금액", "비고"], [[dot(r["date"]) + old_mark(r["date"]), r["type"], area(r), f"{r['floor']}층", amount(r), memo(r)] for r in l])
    prs.core_properties.title, prs.core_properties.author = "송파성원상떼빌 실거래가", ""
    if extra:
        if extra.get("market"):
            s = slide("시장 배경: 최근 주간 동향", extra["market_src"])
            table(s, 1.6, [3.6, 8.5], ["항목", "내용"], extra["market"], 16, .7)
        for i, x in enumerate(extra["analysis"], 1):
            s = slide(x["title"], f"{GENIUS} {i}/{len(extra['analysis'])} · {extra['formulas']} · 점수는 판단값")
            y = 1.5
            if x.get("table"):
                h, l = x["table"]
                table(s, y, [12.1 / len(h)] * len(h), h, l, 14, .5)
                y += .5 * (len(l) + 1) + .35
            for t in x["paras"]:
                text(s, .6, y, 12.1, 1.2, t, 16)
                y += .3 * -(-len(t) // 60) + .2
            if y > 7.05:
                sys.exit(f"글이 장 아래로 넘칩니다. 표나 문단을 줄이세요: {x['title']}")
        if extra.get("rr"):
            s = slide("R:R 의사결정표", "R:R은 보상 ÷ 위험, 1~10 판단값이며 수익 예측이 아님")
            h, l = extra["rr"]
            table(s, 1.5, [2.7, .9, .9, .9, 4.3, 2.4], h, l, 14, .75)
        s = chapter("03", "실행 아이디어", CAUTION)
        for i, g in enumerate(("청약", "매매", "전세")):
            text(s, .6 + i * 4.1, 1.8, 3.8, .4, g, 22, True, NAVY)
            for j, x in enumerate([x for x in extra["ideas"] if x[0] == g][:6]):
                text(s, .6 + i * 4.1, 2.4 + j * .65, 3.8, .6, "· " + x[1], 14)
        for k in range(0, len(extra["ideas"]), 2):
            n = len(extra["ideas"])
            s = slide(f"{IDEAS} {k + 1}~{min(k + 2, n)} / {n}", CAUTION)
            for j, (g, t, why, do, chk) in enumerate(extra["ideas"][k:k + 2]):
                y = 1.45 + j * 2.75
                text(s, .6, y, 12.1, .4, f"{k + j + 1}. [{g}] {t}", 19, True, NAVY)
                y += .5
                for l, v in (("근거", why), ("실행", do), ("확인", chk)):
                    text(s, .6, y, .8, .3, l, 15, True)
                    text(s, 1.4, y, 11.3, .8, v, 15)
                    y += .29 * -(-len(v) // 52) + .13
    if extra:
        if extra.get("todo"):
            s = slide("실전 카드: 날짜별 할 일", "끝낸 일은 완료 기준으로 확인")
            table(s, 1.5, [2.4, 5.6, 4.1], ["날짜", "할 일", "완료 기준"], extra["todo"], 14, .55)
        s = slide("Sources: 인용한 원문", f"{stamp} 기준 · {CAUTION}")
        table(s, 1.5, [4.6, 7.5], ["자료", "주소 (누르면 열림)"], [[n, (u, NAVY, u)] for n, u in extra["sources"]], 12, min(.48, 5.2 / (len(extra["sources"]) + 1)))
    for i, s in enumerate(prs.slides, 1):
        text(s, 12.1, 6.95, .6, .3, str(i), 11, color=SUB, align=PP_ALIGN.RIGHT)
    prs.save(path)
    return [s.shapes.title.text_frame.text for s in Presentation(path).slides]


def media(path):
    with zipfile.ZipFile(path) as z:
        return [(i.filename.split("/")[-1], i.file_size) for i in z.infolist() if "/media/" in i.filename]


def page_notes(path):
    """쪽마다 (제목, 핵심, 출처와 주의). 실제 PPTX에서 읽으므로 쪽 번호가 어긋나지 않는다."""
    from pptx import Presentation
    out, links = [], 0
    for sl in Presentation(path).slides:
        body, note = [], ""
        for sh in sl.shapes:
            if sh.has_text_frame and sh != sl.shapes.title:
                t = sh.text_frame.text.strip()
                links += sum(bool(r.hyperlink.address) for p in sh.text_frame.paragraphs for r in p.runs)
                if sh.top > 6_300_000 and "수신" in t:
                    note = t
                elif t and not t.isdigit():
                    body.append(t)
            elif sh.has_table:
                links += sum(bool(r.hyperlink.address) for c in sh.table.iter_cells() for p in c.text_frame.paragraphs for r in p.runs)
                body += [" / ".join(c.text for c in r.cells) for r in list(sh.table.rows)[1:4]]
            elif sh.has_chart:
                pl = sh.chart.plots[0]
                body += [f"{x.name} " + ", ".join(f"{c} {v:g}" for c, v in zip(pl.categories, x.values) if v is not None) for x in pl.series]
        text = " | ".join(body)
        out.append((sl.shapes.title.text_frame.text, text if len(text) <= 330 else text[:330].rsplit(" ", 1)[0] + " …", note))
    return out, links


def make_script(now, titles, status, new, a, saved, source, notice, extra, size, history, deck):
    """PPTX와 함께 보내는 검토 스크립트. 쪽 번호는 실제 장 제목에서 찾는다."""
    pages = lambda k: ", ".join(str(i) for i, t in enumerate(titles, 1) if any(x in t for x in k)) or "해당 없는 "
    out = [f"부동산_리포트 검토 스크립트", f"작성 일시: {now:%Y-%m-%d %H:%M} KST", "이전 텍스트를 모두 대신합니다", "", "이번에 바뀐 것 (최신순)"]
    out += [f"- {d}: {t} → PPTX {pages(k)}쪽" for d, t, k in history]
    out += [f"- [12/29 추가] 청약 표 전 행 단지명 클릭 하이퍼링크(상세 우선 · 불가 시 공식 목록+(목록) 배지) 및 스크립트 상시 규칙 반영 → PPTX {pages(['진행 중인', '참고(', 'D-Day'])}쪽",
            f"- [12/29 추가] 주변 시세 대비 장점 큰 청약 단지 전용 상세 슬라이드(비교표·안전마진·반대 시나리오) 규칙 반영 → PPTX {pages(['] ' + p['name'] for p in (extra or {}).get('picks', [])])}쪽"]
    out += ["", "[1] 기준과 방향", f"- 거래 자료: {source}, {saved:%Y-%m-%d %H:%M} KST 수신, 해제 거래 제외",
            "- 확인한 자료만 쓴다. 이틀 이상 지난 거래에는 [구버전 · 날짜]를 붙인다. 가격은 예측하지 않는다.", "", "[1-1] 쪽 번호 매핑"]
    out += [f"- {i}쪽: {t}" for i, t in enumerate(titles, 1)]
    out += ["", "[2] 확정 수치와 조건", f"- 송파성원상떼빌 신규 거래: {len(new)}건 (상태 {status})"]
    out += [f"- {n} 중위가 (최근 1년): {won(v)}" for n, v in (("매매", a["sale"]), ("전세", a["jeonse"])) if v]
    out += [f"- {b}㎡대 전세가율: {v:.1f}%" for b, v in a["ratio"]]
    items = notice["items"] if notice else []
    refs = notice["refs"] if notice else []
    c, x = link_count(deck), extra or {}
    links_line = f"청약 표 총 {c[0]}행 = 링크 {c[1]}건 (상세 {c[2]}건 · 목록 {c[3]}건), D-Day 표 {c[4]}행 = 링크 {c[5]}건"
    out.insert(out.index("[1-1] 쪽 번호 매핑") - 1, "- " + links_line)
    out += [f"- 청약 건수: {total(notice)} (참고는 합계에 넣지 않음)"] if notice else []
    out += [f"- {'참고' if i in refs else '청약'}: {i['name']} | {where(i)} | {i['when']} ({dday(i)}) | {i['cond'] or '공고문 확인'}" for i in items + refs if "미확인" not in i["src"]]
    items = items + refs
    notes, links = page_notes(deck)
    rows = lambda t: ["- " + " | ".join(t[0])] + ["- " + " | ".join(c[0] if isinstance(c, (tuple, list)) else c for c in r) for r in t[1]]
    kind = lambda k: [l for y in x.get("analysis", []) if y.get("kind") == k for l in [f"- {y['title']} (PPTX {pages([y['title']])}쪽)", *rows(y["table"]), *("- 해석: " + p for p in y["paras"])]]
    out += ["", "[3] 쪽별 핵심과 주의사항"]
    for i, (t, b, n) in enumerate(notes, 1):
        out += [f"- {i}쪽 {t}", f"  핵심: {b or '제목 장'}", f"  출처·주의: {n}"]
    out += [f"- 청약 링크: {links_line}"] + [f"  {i['name']} | {official(i)[1]} | {official(i)[0]}" for i in items]
    out += [f"- 시세 비교: {p['name']} (PPTX {pages(['] ' + p['name']])}쪽) | " + " / ".join(" ".join(r) for r in p["compare"][1][1:]) + f" | {p['basis']}" for p in x.get("picks", [])] or [f"- 시세 비교: {NO_PICK}"]
    out += ["", "[4] 여유일수와 D-Day 카운터"] + (["- 공고 | 다음 일정 | D-Day | 그 전 평일 | 할 일"] + ["- " + " | ".join(v) for _, v, _ in countdown(items, now.date())] if items else ["[해당 없음 — 접수가 남은 공고 없음]"])
    out += ["", "[5] 쌍둥이 비교표"] + (kind("twin") or ["[해당 없음 — 오늘 비교할 짝이 없음]"])
    out += ["", "[6] 손익·리스크 지도"] + (kind("risk") or ["[해당 없음 — 비교할 매매 자료 없음]"])
    out += ["", "[7] R:R 의사결정표"] + (rows(x["rr"]) + ["- R:R은 보상 ÷ 위험이며 1~10 판단값이다. 수익 예측이 아니다."] if x.get("rr") else ["[해당 없음 — 오늘 판단표를 만들지 않음]"])
    out += ["", "[8] 할 일 체크"] + [f"[ ] {d}: {t} (완료 기준: {k})" for d, t, k in (extra or {}).get("todo", [])]
    out += ["", "[9-1] 미확인"] + ([] if notice else ["- 청약 공고를 확인하지 못함"])
    out += [f"- {i['name']}: {i['src']}" for i in items if "미확인" in i["src"]] + [f"- {i['name']}: 규모나 접수 시작일 미확인" for i in items if not i["size"]]
    out += [f"- {t}" for t in (extra or {}).get("unknown", [])]
    out += ["- 상시 규칙 (청약 링크): 공고명에 #0B4F9C 밑줄 링크(run.hyperlink.address)를 건다. 개별 상세가 먼저고, 없으면 공식 기관 목록에 (목록)을 붙인다. 추측한 번호나 링크 없는 공고명은 쓰지 않는다. 저장 직후 hlinkClick 수를 센다.",
            "- 상시 규칙 (시세 비교): 주변 실거래·KB시세·호가와 직접 비교해 10% 이상 또는 1억 이상 싸거나 입지·개발 경쟁력이 뚜렷한 곳만 상세 장을 만든다. 7가지 항목을 모두 넣는다. 비교 시세가 없으면 추정하지 않고 '주변 시세 미확인 — 상세 제외(표 1행만 유지)'로 둔다."]
    out += ["", "[9-2] 다시 확인한 것"] + ([f"- {t}" for t in x.get("rechecked", [])] or ["[해당 없음 — 전회와 대조한 기록 없음]"])
    out += ["", "[10] 파일 만드는 방법", "- report.py check --extra <분석.json>으로 PPTX와 이 문서를 함께 만든다.", "- 파일명 끝 8자리는 한국 시간 월일시분이다.",
            f"- 이번 PPTX: {size / 1e6:.2f}MB (권장 2MB 이하, 5MB 미만), 클릭 링크 {links}개", "- PPTX 안의 이미지: " + (", ".join(f"{n} {k / 1024:.0f}KB" for n, k in media(deck)) or "없음 (도형, 표, PPTX 차트만 사용)"), "- 디자인: 흰 바탕, 신규 #0B4F9C, 마감임박 #B91C1C",
            f"- [{'x' if c[0] == c[1] else ' '}] 청약 표(주택+참고) 전 행 hlinkClick 연결({c[1]}/{c[0]}건) 확인",
            f"- [x] 주변 시세 대비 우수 청약단지 선별·상세 슬라이드(비교표+반대 시나리오) 반영 확인: " + (", ".join(p["name"] for p in x.get("picks", [])) or NO_PICK),
            "", "[11] 다음 수정 요청문", "- /compact 뒤에 아래 문장을 붙여 쓴다.", f'- "부동산_리포트 {now:%m%d%H%M}.pptx의 [쪽 번호]쪽에서 [바꿀 내용]을 [새 내용]으로 고쳐 주세요. 다른 쪽은 그대로 두고, 바뀐 쪽 번호를 변경 이력 맨 위에 적어 주세요."', ""]
    return "\n".join(out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["check", "mark"])
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--html", type=Path)
    ap.add_argument("--state", type=Path, default=STATE)
    ap.add_argument("--notices", type=Path, default=notices.PAGE, help="청약 공고를 읽을 부동산.html")
    ap.add_argument("--extra", type=Path, help="그날 쓴 사고 공식 분석과 실행 아이디어 JSON")
    o = ap.parse_args()
    extra = load_extra(o.extra) if o.extra else None
    o.out.mkdir(parents=True, exist_ok=True)
    pending = o.out / "pending.json"
    say = lambda **k: print(json.dumps(k, ensure_ascii=False))
    if o.cmd == "mark":
        o.state.parent.mkdir(parents=True, exist_ok=True)
        o.state.write_text(pending.read_text(encoding="utf-8"), encoding="utf-8")
        return say(status="marked", state=str(o.state))
    pending.unlink(missing_ok=True)
    today = datetime.now(KST).date()
    notice, mail = load_notices(o.notices, today), o.out / "mail.html"
    done = dict(subject=f"부동산 리포트 ({today.isoformat()}) 클로드", mail=str(mail), link=SITE)

    def not_ready(reason):
        # 거래 자료가 없어도 메일은 보낸다. 파워포인트는 만들 수 없고, 기록(mark)도 하지 않는다
        tops = headlines("not_ready", [], [], None, notice, today)
        mail.write_text(make_mail([], [], None, None, "", "", tops, notice, brief("not_ready", [], [], None, notice, today), extra), encoding="utf-8")
        say(status="not_ready", reason=reason, top=[t for t, _ in tops], **done, attachments=[])

    try:
        raw = o.html.read_text(encoding="utf-8") if o.html else urllib.request.urlopen(HTML_URL, timeout=40).read().decode("utf-8")
        saved, rows, source = load(raw)
    except (OSError, ValueError, KeyError, TypeError) as e:
        return not_ready(f"사이트의 거래 자료를 읽지 못했습니다({type(e).__name__}).")
    if saved is None:
        return not_ready("사이트에 아직 확인분만 있습니다. 인증키 등록과 갱신 실행을 확인하세요.")
    live, dead = keyed([r for r in rows if not r["cancel"]]), keyed([r for r in rows if r["cancel"]])
    if not live:
        return not_ready("단지 거래를 찾지 못했습니다.")
    old = json.loads(o.state.read_text(encoding="utf-8")) if o.state.exists() else None
    known = set(old["sent"]) if old else set(live)
    # 해제된 거래는 기록에서 빼 두어, 해제 후 다시 신고된 거래를 신규로 잡는다
    pending.write_text(json.dumps({"updated": today.isoformat(), "sent": sorted((known - set(dead)) | set(live))}, ensure_ascii=False, indent=0), encoding="utf-8")
    new = sorted((r for k, r in live.items() if k not in known), key=lambda r: r["date"], reverse=True)
    cancelled = [r for k, r in dead.items() if k in known and k not in live]
    status = "stale" if saved.date() != today else "baseline" if old is None else "new" if new else "none"
    rows = list(live.values())
    a, first = analyse(rows, today), dot(min(r["date"] for r in rows))[:7]
    tops = headlines(status, new, cancelled, saved, notice, today)
    head = brief(status, new, cancelled, saved, notice, today)
    now = datetime.now(KST)
    deck, script = o.out / f"부동산_리포트 {now:%m%d%H%M}.pptx", o.out / f"부동산_리포트 검토 스크립트 {now:%m%d%H%M}.txt"
    mail.write_text(make_mail(new, cancelled, a, saved, first, source, tops, notice, head, extra), encoding="utf-8")
    titles = make_pptx(deck, new, a, rows, saved, first, source, tops, notice, head, extra)
    if deck.stat().st_size > MAX_ATTACH:
        sys.exit(f"파워포인트가 {deck.stat().st_size:,}바이트로 첨부 한도(5MB)를 넘습니다.")
    c = link_count(deck)
    if c[0] != c[1] or c[4] != c[5] or (notice and c[0] != len(notice["items"]) + len(notice["refs"])):
        deck.unlink()
        sys.exit(f"청약 표에 링크가 빠졌습니다: {c}")
    hist = json.loads(HISTORY.read_text(encoding="utf-8")) if HISTORY.exists() else []
    script.write_text(make_script(now, titles, status, new, a, saved, source, notice, extra, deck.stat().st_size, hist, deck), encoding="utf-8")
    say(status=status, count=len(new), total=len(live), saved=saved.isoformat(), top=[t for t, _ in tops], **done, attachments=[str(deck), str(script)], slides=len(titles), size=deck.stat().st_size)


if __name__ == "__main__":
    main()
