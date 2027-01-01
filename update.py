#!/usr/bin/env python3
"""서울 열린데이터광장 실거래가(우선) 또는 국토교통부 실거래가(폴백)를 받아 부동산.html에 담는다.

사용법:
  python update.py [site] [결과 폴더, 기본 site] [--no-key-ok]
                   [--districts 11710|all] [--sale-from 2024] [--sale-to 연도]
                   [--rent-from 연도] [--rent-to 연도]
  python update.py backdata [--districts all|11710,11680] [--out-dir data/backdata]
                            [--output-json 파일] [--sale-from 2024] [--sale-to 연도]
                            [--rent-from 연도] [--rent-to 연도]

- 인증키는 환경변수(저장소에 올리지 말 것):
  SEOUL_OPENAPI_KEY (또는 SEOUL_KEY)  서울 열린데이터광장 Open API
      OA-21275 매매 tbLnOpendataRtmsV, OA-21276 전월세 tbLnOpendataRentV - 우선 사용
  MOLIT_KEY  국토교통부 실거래가 API (RTMSDataSvcAptTrade / RTMSDataSvcAptRent) - 폴백, 같은 폴더 인증키.txt 도 가능
- site(매일 배포): 기본은 송파구(11710) 전체 아파트. 매매 FULL_FROM~올해, 전월세 최근 3년.
- backdata: 서울 25개 구 전체 아파트 실거래를 자치구별 gzip JSON과 manifest.json으로 저장한다.
- 인증키가 없으면 --no-key-ok 일 때 저장된 확인분을 그대로 담는다.
하나라도 받지 못하면 결과 파일을 바꾸지 않고 오류로 끝난다.
"""
import argparse, gzip, http.client, json, os, re, sys, time, urllib.error, urllib.parse, urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
# 서울시 자치구 코드 → 이름 (서울 열린데이터광장 CGG_CD = 국토교통부 LAWD_CD)
SEOUL_GU = {
    "11110": "종로구", "11140": "중구", "11170": "용산구", "11200": "성동구", "11215": "광진구",
    "11230": "동대문구", "11260": "중랑구", "11290": "성북구", "11305": "강북구", "11320": "도봉구",
    "11350": "노원구", "11380": "은평구", "11410": "서대문구", "11440": "마포구", "11470": "양천구",
    "11500": "강서구", "11530": "구로구", "11545": "금천구", "11560": "영등포구", "11590": "동작구",
    "11620": "관악구", "11650": "서초구", "11680": "강남구", "11710": "송파구", "11740": "강동구",
}
GU = {"11710": "송파구"}                    # 기본 자치구(매일 배포)
DEFAULT_DISTRICTS = "11710"
# 기본 단지: 구 전체와 별도로 이름으로 한 번에 받는다 (원자료 이름, 화면 이름)
APT_GU, APT_DONG_CODE, APT_RAW, APT = "11710", "10700", "성원상떼빌", "송파성원상떼빌"
FULL_FROM = 2024                            # 서울 OpenAPI가 제공하는 첫 접수연도(2026-12-23 확인)
MOLIT_FULL_FROM = 2006                      # 국토교통부 매매 실거래가 공개 시작 연도(폴백)
SEOUL_RENT_YEARS = 3                        # 서울 OpenAPI 전월세 제공 범위(최근 3년)
RECENT_MONTHS = 36                          # 국토교통부 폴백에서 담는 최근 개월(전월세)
PAGE = 1000                                 # 서울 OpenAPI 1회 최대 건수
SEOUL_API = os.environ.get("SEOUL_API", "http://openapi.seoul.go.kr:8088")
SEOUL_SALE, SEOUL_RENT = "tbLnOpendataRtmsV", "tbLnOpendataRentV"
SEOUL_SOURCE = "서울 열린데이터광장 부동산 실거래가"
MOLIT_SOURCE = "국토교통부 실거래가"
API = os.environ.get("MOLIT_API", "https://apis.data.go.kr/1613000")
SALE, RENT = "RTMSDataSvcAptTrade", "RTMSDataSvcAptRent"
KST = timezone(timedelta(hours=9))


def env_key(name):
    key = os.environ.get(name, "").strip()
    if re.search(r"\s", key):
        sys.exit(f"{name}에 공백이나 줄바꿈이 있습니다. 키만 다시 복사해 넣어 주세요. 기존 파일은 유지합니다.")
    return key


# 서울 열린데이터광장 화면에서 키를 복사하면 뒤에 발급일이 "(2026/12/23)"처럼 붙어 오고,
# 키와 날짜 사이에 줄바꿈 없는 공백(U+00A0)이 끼는 일이 있다. 그 표기만 떼고 키만 쓴다.
SEOUL_KEY_WITH_DATE = re.compile(r"([0-9A-Za-z]+)\s*\(\d{4}[/.-]\d{1,2}[/.-]\d{1,2}\)")
_SPACE_TRANS = str.maketrans({c: " " for c in "\u00a0\u2007\u202f\u200b\ufeff"})


def get_seoul_key():
    key = ""
    for name in ("SEOUL_OPENAPI_KEY", "SEOUL_KEY"):
        raw = os.environ.get(name, "")
        cleaned = raw.translate(_SPACE_TRANS).strip()
        if not cleaned:
            continue
        m = SEOUL_KEY_WITH_DATE.fullmatch(cleaned)
        key = m.group(1) if m else env_key(name)
        break
    if key and not re.fullmatch(r"[0-9A-Za-z]+", key):
        sys.exit("서울 API 인증키에 공백이나 다른 글자가 섞여 있습니다. 키만 다시 복사해 넣어 주세요. 기존 파일은 유지합니다.")
    return key


def get_molit_key(allow_missing=False):
    # 서울 키가 있으면 국토교통부 키(MOLIT_KEY)와 인증키.txt는 읽거나 검사하지 않고 완전히 무시한다
    if get_seoul_key():
        return ""
    f = HERE / "인증키.txt"
    key = env_key("MOLIT_KEY") or (f.read_text(encoding="utf-8-sig").strip() if f.exists() else "")
    if not key:
        if allow_missing:
            return ""
        sys.exit("인증키가 없습니다. SEOUL_OPENAPI_KEY 또는 MOLIT_KEY 환경변수(또는 인증키.txt)에 넣어 주세요.")
    if re.search(r"\s", key):
        sys.exit("인증키 중간에 공백이나 줄바꿈이 있습니다. 키만 다시 복사해 넣어 주세요. 기존 파일은 유지합니다.")
    return urllib.parse.quote(urllib.parse.unquote(key), safe="")


def parse_districts(value):
    """--districts 값(코드 목록, 구 이름, 'all')을 자치구 코드 목록으로 바꾼다."""
    v = (value or DEFAULT_DISTRICTS).strip()
    if v.lower() in ("all", "서울", "서울시", "seoul"):
        return list(SEOUL_GU)
    names = {n: c for c, n in SEOUL_GU.items()}
    out = []
    for part in [p for p in re.split(r"[,\s]+", v) if p]:
        code = part if part in SEOUL_GU else names.get(part if part.endswith("구") else part + "구")
        if not code:
            sys.exit(f"알 수 없는 자치구 코드/이름입니다: {part} (예: 11710, 11680, all)")
        if code not in out:
            out.append(code)
    return out or list(GU)


def opt_year(v):
    v = "" if v is None else str(v).strip()
    return int(v) if v else None


def _apt_name(dong, name):
    """서울 원자료의 '성원상떼빌'은 화면 이름 '송파성원상떼빌'로 바꾼다."""
    if re.sub(r"\s", "", name) == "성원상떼빌" and dong == "가락동":
        return "송파성원상떼빌"
    return name


# ---------- 서울 열린데이터광장 Open API (우선) ----------

def _first(item, *keys):
    """응답 항목에서 값이 있는 첫 필드를 꺼낸다. 신·구버전 필드명이 달라도 읽히게 한다."""
    for k in keys:
        v = item.get(k)
        if v is not None and str(v).strip() != "":
            return str(v).strip()
    return ""


def _num(v):
    try:
        f = float(str(v).replace(",", "").strip())
    except ValueError:
        return 0
    return int(f) if f == int(f) else f


def _ymd(s):
    d = re.sub(r"\D", "", str(s or ""))
    return f"{d[:4]}-{d[4:6]}-{d[6:8]}" if len(d) >= 8 else ""


def to_seoul_sale_row(item, gu_name=""):
    """서울시 부동산 실거래가(tbLnOpendataRtmsV, OA-21275) 1건 → 대시보드 행. 아파트가 아니면 None."""
    if "아파트" not in _first(item, "BLDG_USG", "HOUSE_TYPE"):
        return None
    date = _ymd(_first(item, "CTRT_DAY", "DEAL_YMD"))
    price = _num(_first(item, "THING_AMT", "OBJ_AMT"))
    dong = _first(item, "STDG_NM", "BJDONG_NM")
    apt = _apt_name(dong, _first(item, "BLDG_NM"))
    area = _num(_first(item, "ARCH_AREA", "BLDG_AREA"))
    if not (date and apt and price and area):
        return None
    # 순서는 부동산.html의 F 배열과 같아야 한다
    # [kind, gu_name, umdNm, aptNm, excluUseAr, date, price, rent, floor, cancel, note, buildYear]
    return ["매매", _first(item, "CGG_NM", "SGG_NM") or gu_name, dong, apt, area, date,
            price, 0, _num(_first(item, "FLR", "FLOOR")),
            1 if _first(item, "RTRCN_DAY", "CNTL_YMD") else 0,
            _first(item, "DCLR_SE", "REQ_GBN"), _num(_first(item, "ARCH_YR", "BUILD_YEAR"))]


def to_seoul_rent_row(item, gu_name=""):
    """서울시 부동산 전월세가(tbLnOpendataRentV, OA-21276) 1건 → 대시보드 행. 아파트가 아니면 None."""
    if "아파트" not in _first(item, "BLDG_USG", "HOUSE_TYPE", "HOUSE_GBN_NM"):
        return None
    date = _ymd(_first(item, "CTRT_DAY", "CNTRCT_DE"))
    dong = _first(item, "STDG_NM", "BJDONG_NM")
    apt = _apt_name(dong, _first(item, "BLDG_NM"))
    area = _num(_first(item, "RENT_AREA", "ARCH_AREA", "BLDG_AREA"))
    if not (date and apt and area):
        return None
    rent_type = _first(item, "RENT_SE", "RENT_GBN")
    monthly = _num(_first(item, "RTFE", "RENT_FEE"))
    kind = "월세" if (rent_type == "월세" or (rent_type != "전세" and monthly > 0)) else "전세"
    if kind == "전세":
        monthly = 0
    return [kind, _first(item, "CGG_NM", "SGG_NM") or gu_name, dong, apt, area, date,
            _num(_first(item, "GRFE", "RENT_GTN")), monthly,
            _num(_first(item, "FLR", "FLR_NO", "FLOOR")), 0,
            _first(item, "NEW_UPDT_YN", "NEW_RON_SECD"), _num(_first(item, "ARCH_YR", "BUILD_YEAR"))]


def seoul_page(service, key, gu, year, start, end, extra=""):
    """서울 OpenAPI 한 페이지 → (row 목록, 전체 건수). 데이터 없음(INFO-200)은 빈 목록으로 본다.
    연결이 끊기거나 응답이 깨지면 1초, 2초, 4초 쉬고 모두 네 번까지 받는다."""
    url = f"{SEOUL_API}/{key}/json/{service}/{start}/{end}/{year}/{gu}/{extra}"
    for attempt in range(4):
        doc = m = None
        try:
            with urllib.request.urlopen(url, timeout=30) as r:
                text = r.read().decode("utf-8", "replace")
            doc = json.loads(text)
            break
        except json.JSONDecodeError:
            # 인증 오류 등은 json 을 요청해도 XML 로 올 수 있다. 둘 다 아니면 깨진 응답이므로 다시 받는다
            m = re.search(r"<CODE>\s*([^<]*)\s*</CODE>.*?<MESSAGE>\s*([^<]*)\s*</MESSAGE>", text, re.S)
            if m:
                break
            if attempt == 3:
                raise RuntimeError(f"서울 {service} {year} {gu}: 응답을 해석하지 못했습니다.") from None
        except (OSError, http.client.HTTPException) as e:
            code = getattr(e, "code", None)
            if attempt == 3 or code in (400, 401, 403, 404):
                # 주소에 인증키가 있으므로 오류에는 종류만 남긴다
                raise RuntimeError(f"서울 {service} {year} {gu}: {type(e).__name__} {code or ''}") from None
        time.sleep(2 ** attempt)
    if m:
        code, msg = m[1].strip(), m[2].strip()
        if code == "INFO-200":
            return [], 0
        raise RuntimeError(f"서울 {service} {year} {gu}: API 오류 {code} {msg}")
    body = doc.get(service) if isinstance(doc, dict) else None
    result = body.get("RESULT") if isinstance(body, dict) else None
    if not result and isinstance(doc, dict):
        result = doc.get("RESULT")
    result = result or {}
    code = str(result.get("CODE", "")).strip()
    msg = str(result.get("MESSAGE", "")).strip()
    if code == "INFO-200":               # 해당 연도·자치구 데이터 없음
        return [], 0
    if code != "INFO-000" or not isinstance(body, dict):
        raise RuntimeError(f"서울 {service} {year} {gu}: API 오류 {code or '응답 없음'} {msg}")
    rows = body.get("row") or []
    total = int(str(body.get("list_total_count") or 0).strip() or 0)
    return rows, total


def seoul_fetch(service, key, gu, year):
    """한 자치구·한 접수연도의 모든 페이지를 이어 받는다."""
    rows, start, pages = [], 1, 0
    while True:
        batch, total = seoul_page(service, key, gu, year, start, start + PAGE - 1)
        pages += 1
        if not batch:
            return rows
        rows += batch
        if (total > 0 and len(rows) >= total) or len(batch) < PAGE or pages >= 500:
            return rows
        start += PAGE


def seoul_fetch_apt(service, key, year):
    """기본 단지 거래만 이름으로 받는다. 전체 건수와 다르면 실패로 끝낸다."""
    q = urllib.parse.quote
    # 자치구명/법정동코드/지번구분/지번구분명/본번/부번/건물명 순서이며 %20은 조건 없음
    extra = f"{q(SEOUL_GU[APT_GU])}/{APT_DONG_CODE}/%20/%20/%20/%20/{q(APT_RAW)}/"
    rows, total, start = [], 0, 1
    while start == 1 or start <= total:
        batch, total = seoul_page(service, key, APT_GU, year, start, start + PAGE - 1, extra)
        rows += batch
        start += PAGE
    if len(rows) != total:
        raise RuntimeError(f"서울 {service} {year} {APT}: {total}건 중 {len(rows)}건만 받았습니다.")
    return rows


def dedup_rows(rows):
    """완전히 같은 행은 한 번만 남기고 최근 계약일 순으로 정렬한다."""
    seen, out = set(), []
    for r in rows:
        k = tuple(r)
        if k not in seen:
            seen.add(k)
            out.append(r)
    out.sort(key=lambda r: (r[5], r[0], r[2], r[3], r[4], r[6], r[7], r[8] or 0), reverse=True)
    return out


def collect_seoul(key, districts, sale_years, rent_years, workers=4):
    """서울 OpenAPI에서 자치구·연도별 아파트 실거래(매매·전월세)를 받아 중복 제거해 돌려준다."""
    jobs = [(SEOUL_SALE, g, y) for g in districts for y in sale_years] + \
           [(SEOUL_RENT, g, y) for g in districts for y in rent_years]

    def run(job):
        service, gu, year = job
        conv = to_seoul_sale_row if service == SEOUL_SALE else to_seoul_rent_row
        return [r for r in (conv(i, SEOUL_GU.get(gu, "")) for i in seoul_fetch(service, key, gu, year)) if r]

    with ThreadPoolExecutor(workers) as ex:
        rows = [r for part in ex.map(run, jobs) for r in part]
        if APT_GU in districts:
            # 구 전체는 쪽을 나눠 받는 동안 일부가 빠질 수 있어 기본 단지는 따로 받아 합친다(겹치면 한 건으로 정리)
            def run_apt(job):
                conv = to_seoul_sale_row if job[0] == SEOUL_SALE else to_seoul_rent_row
                return [r for r in (conv(i, SEOUL_GU[APT_GU]) for i in seoul_fetch_apt(job[0], key, job[2])) if r]

            own = [r for part in ex.map(run_apt, [j for j in jobs if j[1] == APT_GU]) for r in part]
            if not own and any(r[3] == APT for r in rows):
                raise RuntimeError(f"{APT} 거래를 이름으로 찾지 못했습니다. 원자료의 단지 이름을 확인하세요.")
            rows += own
    return dedup_rows(rows)


def keep_old_apt(rows, html, year):
    """서울 API는 최근 3년 접수분만 준다. 그보다 오래된 기본 단지 거래는 저장소의 부동산.html에서 이어 쓴다.
    이미 받은 거래와 같으면(해제 여부만 달라도) 받은 쪽을 남긴다."""
    m = re.search(r'<script id="embedded" type="application/json">(.*?)</script>', html, re.S)
    try:
        stored = json.loads(m[1])["rows"] if m else []
    except (ValueError, KeyError, TypeError):
        stored = []
    got = {tuple(r[:9]) for r in rows}
    old = [r for r in stored if r[3] == APT and r[5] < f"{year}-01-01" and tuple(r[:9]) not in got]
    return dedup_rows(rows + old), len(old)


# ---------- 국토교통부 실거래가 API (폴백) ----------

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
            if code == "03":             # 해당 월 데이터 없음
                return items
            msg = root.findtext(".//resultMsg") or root.findtext(".//returnAuthMsg")
            raise RuntimeError(f"{service} {ym}: API 오류 {code} {msg}")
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
    dong = t("umdNm")
    # 순서는 부동산.html의 F 배열과 같아야 한다
    return [kind, gu_name, dong, _apt_name(dong, t("aptNm")), num(n("excluUseAr")), date,
            num(n("dealAmount" if sale else "deposit")), rent, num(n("floor")),
            1 if sale and (t("cdealType") or t("cdealDay")) else 0,
            t("dealingGbn" if sale else "contractType"), num(n("buildYear"))]


def collect_molit(key, now, districts):
    """국토교통부 폴백: 자치구 전체 아파트. 매매는 MOLIT_FULL_FROM~현재, 전월세는 최근 RECENT_MONTHS개월."""
    this = now.year * 12 + now.month - 1
    sale_months = range(MOLIT_FULL_FROM * 12, this + 1)
    rent_months = range(max(2011 * 12, this - RECENT_MONTHS + 1), this + 1)
    jobs = [(SALE, g, m) for g in districts for m in sale_months] + \
           [(RENT, g, m) for g in districts for m in rent_months]

    def run(job):
        s, g, m = job
        gu_name = SEOUL_GU.get(g, GU.get(g, ""))
        return [to_row(i, s, gu_name) for i in fetch(s, g, f"{m // 12}{m % 12 + 1:02}", key)]

    with ThreadPoolExecutor(4) as ex:
        rows = [r for part in ex.map(run, jobs) for r in part]
    return dedup_rows(rows)


# ---------- 결과 저장 ----------

def inject_html(html, rows, saved_at, source=MOLIT_SOURCE):
    data = json.dumps({"savedAt": saved_at, "source": source, "rows": rows},
                      ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
    html, n = re.subn(r'(<script id="embedded" type="application/json">).*?(</script>)',
                      lambda m: m[1] + data + m[2], html, count=1, flags=re.S)
    if n != 1:
        sys.exit("부동산.html에서 데이터를 넣을 자리를 찾지 못했습니다.")
    return html


def write_site(out, html):
    out.mkdir(parents=True, exist_ok=True)
    (out / "부동산.html").write_text(html, encoding="utf-8")
    (out / "index.html").write_text('<!DOCTYPE html><html lang="ko"><meta charset="utf-8"><title>서울 아파트 실거래가</title><meta http-equiv="refresh" content="0;url=부동산.html"><a href="부동산.html">대시보드 열기</a></html>', encoding="utf-8")


def write_json_file(path, obj, gz=False):
    text = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
    path = Path(path)
    if gz:
        with gzip.open(path, "wb", compresslevel=6) as f:
            f.write(text.encode("utf-8"))
    else:
        path.write_text(text, encoding="utf-8")


def _counts(rows):
    c = {"매매": 0, "전세": 0, "월세": 0}
    for r in rows:
        if r[0] in c:
            c[r[0]] += 1
    return c


def run_backdata(key, districts, sale_years, rent_years, out_dir, output_json=None, now=None, workers=4):
    """서울 25개 자치구 아파트 백데이터를 자치구별 gzip JSON + manifest.json 으로 저장한다."""
    now = now or datetime.now(KST)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    saved_at = int(now.timestamp() * 1000)
    manifest = {"savedAt": saved_at,
                "source": "서울 열린데이터광장 OA-21275(매매)·OA-21276(전월세)",
                "schema": "부동산.html embedded rows (12필드)",
                "saleYears": sale_years, "rentYears": rent_years,
                "districts": {}, "totalRows": 0}
    mpath = out / "manifest.json"
    all_rows = []
    for code in districts:
        rows = collect_seoul(key, [code], sale_years, rent_years, workers)
        name = SEOUL_GU.get(code, code)
        fname = f"{code}.json.gz"
        payload = {"savedAt": saved_at, "source": SEOUL_SOURCE, "guCode": code, "guName": name,
                   "saleYears": sale_years, "rentYears": rent_years,
                   "counts": _counts(rows), "rows": rows}
        write_json_file(out / fname, payload, gz=True)
        manifest["districts"][code] = {"name": name, "rows": len(rows), "counts": _counts(rows),
                                       "file": fname, "bytes": (out / fname).stat().st_size}
        manifest["totalRows"] += len(rows)
        mpath.write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
        all_rows += rows
        print(f"{name}({code}): {len(rows):,}건 → {out / fname}")
    if output_json:
        p = Path(output_json)
        p.parent.mkdir(parents=True, exist_ok=True)
        combined = {"savedAt": saved_at, "source": SEOUL_SOURCE, "districts": list(districts),
                    "saleYears": sale_years, "rentYears": rent_years,
                    "counts": _counts(all_rows), "rows": dedup_rows(all_rows)}
        write_json_file(p, combined, gz=str(p).lower().endswith(".gz"))
    return manifest


# ---------- 명령 ----------

def cmd_site(args):
    out = Path(args.out)
    now = datetime.now(KST)
    skey = get_seoul_key()
    # 국토교통부 키는 서울 키가 없을 때만 읽는다. 쓰지 않는 값이 잘못돼도 갱신을 막지 않는다
    mkey = "" if skey else get_molit_key(allow_missing=True)
    if not skey and not mkey:
        if not args.no_key_ok:
            sys.exit("인증키가 없습니다. SEOUL_OPENAPI_KEY(서울) 또는 MOLIT_KEY(국토교통부) 환경변수나 인증키.txt에 넣어 주세요.")
        write_site(out, (HERE / "부동산.html").read_text(encoding="utf-8"))
        print("::warning::SEOUL_OPENAPI_KEY·MOLIT_KEY가 없어 저장된 데이터로 배포합니다. 실거래가는 갱신되지 않았습니다.")
        return
    districts = parse_districts(args.districts)
    if skey:
        sale_from = opt_year(args.sale_from) or FULL_FROM
        sale_to = opt_year(args.sale_to) or now.year
        rent_to = opt_year(args.rent_to) or now.year
        rent_from = opt_year(args.rent_from) or (rent_to - SEOUL_RENT_YEARS + 1)
        if sale_from > sale_to or rent_from > rent_to:
            sys.exit("연도 범위(시작~끝)가 거꾸로입니다.")
        rows = collect_seoul(skey, districts, list(range(sale_from, sale_to + 1)), list(range(rent_from, rent_to + 1)))
        source = SEOUL_SOURCE
    else:
        rows = collect_molit(mkey, now, districts)
        source = MOLIT_SOURCE
    if not rows:
        sys.exit("받은 거래가 없어 파일을 바꾸지 않았습니다.")
    page = (HERE / "부동산.html").read_text(encoding="utf-8")
    if skey and APT_GU in districts:
        rows, kept = keep_old_apt(rows, page, now.year - SEOUL_RENT_YEARS + 1)
        if kept:
            print(f"{APT}: 서울 API가 더 주지 않는 예전 거래 {kept}건을 저장된 자료에서 이어 씁니다.")
    html = inject_html(page, rows, int(now.timestamp() * 1000), source)
    write_site(out, html)
    apts = len({(r[2], r[3]) for r in rows})
    print(f"[{source}] {len(districts)}개 자치구 {apts:,}개 단지 {len(rows):,}건 저장, 가장 최근 계약일 {max(r[5] for r in rows)}")


def cmd_backdata(args):
    key = get_seoul_key()
    if not key:
        sys.exit("backdata는 서울 열린데이터광장 인증키(SEOUL_OPENAPI_KEY 또는 SEOUL_KEY)가 필요합니다.")
    now = datetime.now(KST)
    districts = parse_districts(args.districts)
    sale_from = opt_year(args.sale_from) or FULL_FROM
    sale_to = opt_year(args.sale_to) or now.year
    rent_to = opt_year(args.rent_to) or now.year
    rent_from = opt_year(args.rent_from) or (rent_to - SEOUL_RENT_YEARS + 1)
    if sale_from > sale_to or rent_from > rent_to:
        sys.exit("연도 범위(시작~끝)가 거꾸로입니다.")
    manifest = run_backdata(key, districts, list(range(sale_from, sale_to + 1)), list(range(rent_from, rent_to + 1)),
                            args.out_dir, args.output_json, now)
    print(f"백데이터 {len(districts)}개 자치구 {manifest['totalRows']:,}건 → {args.out_dir}")


def build_parser():
    ap = argparse.ArgumentParser(description="서울/국토교통부 실거래가로 부동산.html을 갱신한다.")
    sub = ap.add_subparsers(dest="cmd")

    def add_years(p):
        p.add_argument("--sale-from", default=None, help="매매 시작 연도 (기본 2024)")
        p.add_argument("--sale-to", default=None, help="매매 끝 연도 (기본 올해)")
        p.add_argument("--rent-from", default=None, help="전월세 시작 연도 (기본 최근 3년)")
        p.add_argument("--rent-to", default=None, help="전월세 끝 연도 (기본 올해)")

    s = sub.add_parser("site", help="매일 배포하는 대시보드(부동산.html) 갱신")
    s.add_argument("out", nargs="?", default=str(HERE / "site"), help="결과 폴더 (기본 site)")
    s.add_argument("--no-key-ok", action="store_true", help="인증키가 없으면 저장된 확인분을 그대로 담는다")
    s.add_argument("--districts", default=os.environ.get("SEOUL_GU", DEFAULT_DISTRICTS),
                   help="자치구 코드 목록(쉼표) 또는 all (기본 11710 송파구, 환경변수 SEOUL_GU)")
    add_years(s)

    b = sub.add_parser("backdata", help="서울 25개 구 전체 아파트 백데이터(gzip JSON) 수집")
    b.add_argument("--districts", default=os.environ.get("SEOUL_GU", "all"),
                   help="자치구 코드 목록(쉼표) 또는 all (기본 all)")
    b.add_argument("--out-dir", default=str(HERE / "data" / "backdata"), help="저장 폴더 (기본 data/backdata)")
    b.add_argument("--output-json", default=None, help="전체 자치구를 합친 JSON 파일 경로 (.gz면 gzip)")
    add_years(b)
    return ap


def main(argv=None):
    raw = list(sys.argv[1:] if argv is None else argv)
    if not raw:
        raw = ["site"]
    elif raw[0] not in ("site", "backdata"):
        raw = ["site"] + raw          # 예전 사용법: python update.py [결과 폴더] [--no-key-ok]
    args = build_parser().parse_args(raw)
    if args.cmd == "backdata":
        cmd_backdata(args)
    else:
        cmd_site(args)


if __name__ == "__main__":
    try:
        main()
    except RuntimeError as e:
        mode = "백데이터 수집 실패" if sys.argv[1:2] == ["backdata"] else "갱신 실패, 기존 파일 유지"
        sys.exit(f"{mode}: {e}")
