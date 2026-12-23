#!/usr/bin/env python3
"""배포된 대시보드에서 송파성원상떼빌 신규 거래를 찾아 메일 본문과 파워포인트를 만든다.

메일에는 부동산.html(약 7.6MB)을 첨부하지 않는다. 메일 크기 제한 때문에 본문에 웹 배포 링크를 크게 넣고 PPTX만 첨부한다.

report.py check --out 폴더 [--html 파일]   신규 거래 확인, 있으면 결과물 생성
report.py mark --out 폴더                  발송이 끝난 뒤 보낸 거래로 기록
마지막 줄에 JSON을 출력한다. status: new / none / baseline / stale / not_ready
"""
import argparse, html, json, re, sys, urllib.request
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from statistics import median

SITE = "https://maxkanghoil-beep.github.io/seoul-apt-dashboard/"
HTML_URL = SITE + "%EB%B6%80%EB%8F%99%EC%82%B0.html"
STATE = Path(__file__).resolve().parents[3] / "data" / "sent.json"
FIELDS = ["type", "gu", "dong", "apt", "area", "date", "price", "rent", "floor", "cancel", "note", "year"]
KST = timezone(timedelta(hours=9))
SALE, JEONSE = "257DE0", "F47230"
INK, SUB, LINE, SOFT = "191919", "666666", "D9D9D9", "F5F6F8"


def won(v):
    e, m = divmod(round(v), 10000)
    return " ".join(x for x in (f"{e:,}억" if e else "", f"{m:,}만" if m or not e else "") if x)


amount = lambda r: f"{won(r['price'])} / {r['rent']:,}만" if r["type"] == "월세" else won(r["price"])
area = lambda r: f"{r['area']:g}㎡({round(r['area'] / 3.3058)}평)"
dot = lambda d: d.replace("-", ".")
band = lambda r: int(r["area"])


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


def make_mail(new, cancelled, a, saved, first, source):
    e = html.escape
    td = 'style="padding:8px 10px;border-bottom:1px solid #ddd"'
    table = lambda head, body: ('<table style="border-collapse:collapse;font-size:15px"><tr>' + "".join(f'<th align="left" {td}>{e(h)}</th>' for h in head) + "</tr>"
                                + "".join("<tr>" + "".join(f"<td {td}>{e(c)}</td>" for c in r) + "</tr>" for r in body) + "</table>")
    hit = {(band(r), r["type"]) for r in new}
    p = [f"<p><b>송파성원상떼빌에 새로 신고된 거래가 {len(new)}건 있습니다.</b></p>",
         f'<p style="font-size:20px;margin:14px 0"><b>대시보드 바로 보기:</b> <a href="{SITE}" style="color:#1a5fb4">{SITE}</a></p>',
         table(["계약일", "유형", "면적", "층", "금액", "비고"], [[dot(r["date"]), r["type"], area(r), f"{r['floor']}층", amount(r), r["note"] or ""] for r in new[:30]])]
    if len(new) > 30:
        p.append(f"<p>나머지 {len(new) - 30}건은 대시보드에서 볼 수 있습니다.</p>")
    ch = [c for c in a["change"] if (c["band"], c["type"]) in hit]
    if ch:
        p += ["<p><b>해당 면적의 가격 변화</b></p>",
              table(["면적", "최근 거래", "직전 대비", "1년 전 대비", "최고가 대비"], [[f"{c['band']}㎡대 {c['type']}", f"{won(c['last']['price'])} ({dot(c['last']['date'])})", diff(c["last"]["price"], c["prev"] and c["prev"]["price"]), diff(c["last"]["price"], c["year"]), vs_top(c)] for c in ch])]
    if cancelled:
        p.append("<p><b>해제된 거래:</b> " + e(", ".join(f"{dot(r['date'])} {r['type']} {area(r)} {amount(r)}" for r in cancelled)) + "</p>")
    p.append(f'<p>첨부: 송파성원상떼빌 실거래가 파워포인트(PPTX). 대시보드 HTML은 파일 크기(약 7.6MB) 때문에 첨부하지 않으니 위의 웹 링크로 보세요.</p>')
    p.append(f"<p style=\"color:#666;font-size:13px\">출처: {source}, {saved:%Y.%m.%d %H:%M} 수신. 최고가는 {first} 이후 신고된 거래 기준이며 해제 거래는 제외했습니다. 1년 전 가격은 1년 전 오늘의 앞뒤 3개월 중위가입니다.</p>")
    return "\n".join(p)


def make_pptx(path, new, a, rows, saved, first, source):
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

    def slide(title, note):
        sl = prs.slides.add_slide(layout)
        tf = sl.shapes.title.text_frame
        tf.vertical_anchor, tf.word_wrap = MSO_ANCHOR.MIDDLE, True
        tf.margin_left = 0
        p = tf.paragraphs[0]
        p.alignment = PP_ALIGN.LEFT
        r = p.add_run()
        r.text, r.font.size, r.font.bold, r.font.color.rgb = title, Pt(30), True, rgb(INK)
        text(sl, .6, 6.95, 12.1, .3, note, 11, color=SUB)
        return sl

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
                r.text, r.font.size, r.font.bold, r.font.color.rgb = s, Pt(size), i == 0, rgb(SUB if i == 0 else INK)
                pr = c._tc.get_or_add_tcPr()
                ln = etree.SubElement(pr, qn("a:lnB"), w="6350")
                etree.SubElement(etree.SubElement(ln, qn("a:solidFill")), qn("a:srgbClr"), val=LINE)
                fills = [x for x in pr if x.tag == qn("a:solidFill")]
                for x in fills:
                    pr.remove(x); pr.append(x)  # 스키마 순서: 테두리 다음 채우기

    src = f"출처: {source}, {saved:%Y.%m.%d %H:%M} 수신 · 해제 거래 제외"
    # 1. 요약
    s = slide(f"송파성원상떼빌, 새로 신고된 거래 {len(new)}건", src + " · 중위가와 전세가율은 최근 1년 기준")
    ratio = sum(x[1] for x in a["ratio"]) / len(a["ratio"]) if a["ratio"] else None
    for i, (l, v) in enumerate([("매매 중위가", won(a["sale"]) if a["sale"] else "–"), ("전세 중위가", won(a["jeonse"]) if a["jeonse"] else "–"), ("전세가율 (면적별 평균)", f"{ratio:.1f}%" if ratio else "–")]):
        x = .6 + i * 4.1
        b = s.shapes.add_shape(MSO_SHAPE.RECTANGLE, I(x), I(1.5), I(3.9), I(1.35))
        b.fill.solid(); b.fill.fore_color.rgb = rgb(SOFT); b.line.fill.background(); b.shadow.inherit = False
        text(s, x + .25, 1.68, 3.4, .3, l, 14, color=SUB)
        text(s, x + .25, 2.03, 3.4, .6, v, 28, True)
    text(s, .6, 3.15, 8, .35, "신규 거래" + (f" (최근 {6}건, 전체는 메일과 대시보드 참고)" if len(new) > 6 else ""), 16, True)
    table(s, 3.6, [1.8, 1.3, 2.6, 1.2, 3.2, 2.0], ["계약일", "유형", "전용면적", "층", "금액", "비고"], [[dot(r["date"]), r["type"], area(r), f"{r['floor']}층", amount(r), r["note"] or ""] for r in new[:6]])
    # 2. 가격 변화: 신규 거래가 있는 면적을 먼저
    hit = {(band(r), r["type"]) for r in new}
    ch = sorted(a["change"], key=lambda c: ((c["band"], c["type"]) not in hit, c["days"]))[:10]
    s = slide("오늘 기준, 최근 거래는 이렇게 달라졌습니다", f"{src} · 최고가는 {first} 이후 기준" + (" · 최근 거래가 있는 10개 항목" if len(a["change"]) > 10 else ""))
    table(s, 1.5, [1.9, 2.9, 2.5, 2.4, 2.4], ["면적·유형", "최근 거래", "직전 거래 대비", "1년 전 대비", "최고가 대비"],
          [[f"{c['band']}㎡대 {c['type']}", f"{won(c['last']['price'])} ({c['days']}일 전)", diff(c["last"]["price"], c["prev"] and c["prev"]["price"]), diff(c["last"]["price"], c["year"]), vs_top(c)] for c in ch], 13, .45)
    # 3. 면적별 추이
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
    # 4. 전세가율
    if a["ratio"]:
        l = a["ratio"][-10:] if len(a["ratio"]) > 10 else a["ratio"]
        hi = max(l, key=lambda x: x[1])
        s = slide(f"전세가율은 {hi[0]}㎡대가 {hi[1]:.1f}%로 가장 높습니다" if len(l) > 1 else f"{hi[0]}㎡대 전세가율은 {hi[1]:.1f}%입니다", src + " · 최근 1년 전세 중위가 ÷ 매매 중위가, 매매와 전세의 계약 시기는 다를 수 있음")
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
    # 5. 최근 거래
    l = sorted(rows, key=lambda r: r["date"], reverse=True)[:11]
    s = slide("최근 계약된 거래", src + " · 신고 기한 때문에 최근 거래는 아직 빠져 있을 수 있음")
    table(s, 1.5, [1.9, 1.3, 2.7, 1.2, 3.0, 2.0], ["계약일", "유형", "전용면적", "층", "금액", "비고"], [[dot(r["date"]), r["type"], area(r), f"{r['floor']}층", amount(r), r["note"] or ""] for r in l])
    prs.core_properties.title, prs.core_properties.author = "송파성원상떼빌 실거래가", ""
    prs.save(path)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["check", "mark"])
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--html", type=Path)
    ap.add_argument("--state", type=Path, default=STATE)
    o = ap.parse_args()
    o.out.mkdir(parents=True, exist_ok=True)
    pending = o.out / "pending.json"
    say = lambda **k: print(json.dumps(k, ensure_ascii=False))
    if o.cmd == "mark":
        o.state.parent.mkdir(parents=True, exist_ok=True)
        o.state.write_text(pending.read_text(encoding="utf-8"), encoding="utf-8")
        return say(status="marked", state=str(o.state))
    pending.unlink(missing_ok=True)
    raw = o.html.read_text(encoding="utf-8") if o.html else urllib.request.urlopen(HTML_URL, timeout=40).read().decode("utf-8")
    saved, rows, source = load(raw)
    today = datetime.now(KST).date()
    if saved is None:
        return say(status="not_ready", reason="사이트에 아직 확인분만 있습니다. 인증키 등록과 갱신 실행을 확인하세요.")
    if saved.date() != today:
        return say(status="stale", saved=saved.isoformat(), reason="오늘 갱신된 데이터가 아닙니다.")
    live, dead = keyed([r for r in rows if not r["cancel"]]), keyed([r for r in rows if r["cancel"]])
    if not live:
        return say(status="not_ready", reason="단지 거래를 찾지 못했습니다.")
    old = json.loads(o.state.read_text(encoding="utf-8")) if o.state.exists() else None
    known = set(old["sent"]) if old else set()
    # 해제된 거래는 기록에서 빼 두어, 해제 후 다시 신고된 거래를 신규로 잡는다
    pending.write_text(json.dumps({"updated": today.isoformat(), "sent": sorted((known - set(dead)) | set(live))}, ensure_ascii=False, indent=0), encoding="utf-8")
    if old is None:
        return say(status="baseline", count=len(live))
    new = sorted((r for k, r in live.items() if k not in known), key=lambda r: r["date"], reverse=True)
    if not new:
        return say(status="none", count=len(live))
    cancelled = [r for k, r in dead.items() if k in known and k not in live]
    rows = list(live.values())
    a, first = analyse(rows, today), dot(min(r["date"] for r in rows))[:7]
    deck, mail = o.out / f"송파성원상떼빌_실거래가_{today:%Y%m%d}.pptx", o.out / "mail.html"
    mail.write_text(make_mail(new, cancelled, a, saved, first, source), encoding="utf-8")
    make_pptx(deck, new, a, rows, saved, first, source)
    say(status="new", count=len(new), subject=f"송파성원상떼빌 신규 거래 {len(new)}건 ({today.isoformat()})", mail=str(mail), link=SITE, attachments=[str(deck)])


if __name__ == "__main__":
    main()
