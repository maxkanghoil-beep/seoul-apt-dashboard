#!/usr/bin/env python3
"""국토교통부 실거래가 API에서 거래를 받아 부동산.html에 담는다.

사용법: python update.py [결과 폴더, 기본 site]
--no-key-ok: 인증키가 없으면 저장된 확인분을 그대로 담는다
인증키: 환경변수 MOLIT_KEY 또는 같은 폴더의 인증키.txt (저장소에 올리지 말 것)
하나라도 받지 못하면 결과 파일을 바꾸지 않고 오류로 끝난다.
"""
import json, os, re, sys, time, urllib.error, urllib.parse, urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
GU = {"11710": "송파구"}            # 조회할 자치구: 시군구 코드 → 이름
KEEP_APT = ("가락동", "성원상떼빌")  # 이 단지는 최고가 계산을 위해 전체 기간을 담는다
FULL_FROM = 2006                    # 매매 실거래가 공개 시작 연도
RECENT_MONTHS = 36                  # 나머지 단지는 최근 이만큼만 담는다
API = os.environ.get("MOLIT_API", "https://apis.data.go.kr/1613000")
SALE, RENT = "RTMSDataSvcAptTrade", "RTMSDataSvcAptRent"
KST = timezone(timedelta(hours=9))


def get_key():
    f = HERE / "인증키.txt"
    key = os.environ.get("MOLIT_KEY", "").strip() or (f.read_text(encoding="utf-8-sig").strip() if f.exists() else "")
    if not key and "--no-key-ok" in sys.argv:
        return ""
    if not key:
        sys.exit("인증키가 없습니다. MOLIT_KEY 환경변수나 인증키.txt에 넣어 주세요.")
    if re.search(r"\s", key):
        sys.exit("인증키 중간에 공백이나 줄바꿈이 있습니다. 키만 다시 복사해 넣어 주세요. 기존 파일은 유지합니다.")
    return urllib.parse.quote(urllib.parse.unquote(key), safe="")


def fetch(service, gu, ym, key):
    items, page = [], 1
    while True:
        url = f"{API}/{service}/get{service}?serviceKey={key}&LAWD_CD={gu}&DEAL_YMD={ym}&numOfRows=1000&pageNo={page}"
        for attempt in range(4):
            try:
                with urllib.request.urlopen(url, timeout=30) as r:
                    root = ET.fromstring(r.read())
                break
            except (urllib.error.URLError, OSError, ET.ParseError) as e:
                code = getattr(e, "code", None)
                if attempt == 3 or code in (400, 401, 403):
                    # 주소에 인증키가 있으므로 오류에는 종류만 남긴다
                    why = re.search(r"<returnAuthMsg>([^<]*)", e.read().decode("utf-8", "replace")) if code else None
                    raise RuntimeError(f"{service} {ym}: {type(e).__name__} {code or ''} {why[1] if why else ''}") from None
                time.sleep(2 ** attempt)
        code = root.findtext(".//resultCode") or root.findtext(".//returnReasonCode")
        if code not in ("00", "000"):
            raise RuntimeError(f"{service} {ym}: API 오류 {code} {root.findtext('.//resultMsg') or root.findtext('.//returnAuthMsg')}")
        got = root.findall(".//item")
        items += got
        if not got or len(items) >= int(root.findtext(".//totalCount") or 0):
            return items
        page += 1


def to_row(item, service, gu_name):
    t = lambda k: (item.findtext(k) or "").strip()
    n = lambda k: float(t(k).replace(",", "") or 0)
    num = lambda v: int(v) if v == int(v) else v
    sale = service == SALE
    rent = 0 if sale else num(n("monthlyRent"))
    kind = "매매" if sale else "월세" if rent else "전세"
    date = f"{int(t('dealYear')):04}-{int(t('dealMonth')):02}-{int(t('dealDay')):02}"
    # 순서는 부동산.html의 F 배열과 같아야 한다
    return [kind, gu_name, t("umdNm"), t("aptNm"), num(n("excluUseAr")), date,
            num(n("dealAmount" if sale else "deposit")), rent, num(n("floor")),
            1 if sale and (t("cdealType") or t("cdealDay")) else 0,
            t("dealingGbn" if sale else "contractType"), num(n("buildYear"))]


def write_site(out, html):
    out.mkdir(parents=True, exist_ok=True)
    (out / "부동산.html").write_text(html, encoding="utf-8")
    (out / "index.html").write_text('<!DOCTYPE html><html lang="ko"><meta charset="utf-8"><title>서울 아파트 실거래가</title><meta http-equiv="refresh" content="0;url=부동산.html"><a href="부동산.html">대시보드 열기</a></html>', encoding="utf-8")


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    out = Path(args[0] if args else HERE / "site")
    key, now = get_key(), datetime.now(KST)
    if not key:
        write_site(out, (HERE / "부동산.html").read_text(encoding="utf-8"))
        print("::warning::MOLIT_KEY가 없어 저장된 확인분으로 배포합니다. 실거래가는 갱신되지 않았습니다.")
        return
    this = now.year * 12 + now.month - 1
    months = range(FULL_FROM * 12, this + 1)
    jobs = [(s, g, m) for g in GU for s in (SALE, RENT) for m in months if s == SALE or m >= 2011 * 12]

    def run(job):
        s, g, m = job
        rows = [to_row(i, s, GU[g]) for i in fetch(s, g, f"{m // 12}{m % 12 + 1:02}", key)]
        if m > this - RECENT_MONTHS:
            return rows
        return [r for r in rows if r[2] == KEEP_APT[0] and KEEP_APT[1] in re.sub(r"\s", "", r[3])]

    with ThreadPoolExecutor(4) as ex:
        rows = [r for part in ex.map(run, jobs) for r in part]
    if not rows:
        sys.exit("받은 거래가 없어 파일을 바꾸지 않았습니다.")
    html = (HERE / "부동산.html").read_text(encoding="utf-8")
    data = json.dumps({"savedAt": int(now.timestamp() * 1000), "rows": rows}, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
    html, n = re.subn(r'(<script id="embedded" type="application/json">).*?(</script>)', lambda m: m[1] + data + m[2], html, count=1, flags=re.S)
    if n != 1:
        sys.exit("부동산.html에서 데이터를 넣을 자리를 찾지 못했습니다.")
    write_site(out, html)
    print(f"{len(rows):,}건 저장, 가장 최근 계약일 {max(r[5] for r in rows)}")


if __name__ == "__main__":
    try:
        main()
    except RuntimeError as e:
        sys.exit(f"갱신 실패, 기존 파일 유지: {e}")
