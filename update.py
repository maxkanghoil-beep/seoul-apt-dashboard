#!/usr/bin/env python3
"""서울 열린데이터광장의 부동산 실거래가를 받아 부동산.html에 담는다.

사용법: python update.py [결과 폴더, 기본 site] [--no-key-ok]
--no-key-ok: 인증키가 없으면 저장된 데이터를 그대로 담는다
인증키: 환경변수 SEOUL_KEY 또는 같은 폴더의 인증키.txt (저장소에 올리지 말 것)
하나라도 받지 못하면 결과 파일을 바꾸지 않고 오류로 끝난다.
"""
import json, os, re, sys, time, urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
GU_CODE, GU = "11710", "송파구"
DONG_CODE, DONG, RAW_APT = "10700", "가락동", "성원상떼빌"  # 원자료에 적힌 기본 단지 이름
APT = "송파성원상떼빌"                             # 화면에 쓰는 이름
FULL_FROM = 2024                                   # 서울시 API가 제공하는 첫 접수연도
OTHER_DAYS = 365                                   # 다른 단지는 최근 1년만 담는다
API = os.environ.get("SEOUL_API", "http://openapi.seoul.go.kr:8088")
SALE, RENT = "tbLnOpendataRtmsV", "tbLnOpendataRentV"
SOURCE = "서울 열린데이터광장 부동산 실거래가"
KST = timezone(timedelta(hours=9))
Q = urllib.request.quote


def get_key():
    f = HERE / "인증키.txt"
    key = os.environ.get("SEOUL_KEY", "").strip() or (f.read_text(encoding="utf-8-sig").strip() if f.exists() else "")
    if not key and "--no-key-ok" in sys.argv:
        return ""
    if not key:
        sys.exit("인증키가 없습니다. SEOUL_KEY 환경변수나 인증키.txt에 넣어 주세요.")
    if not re.fullmatch(r"[0-9A-Za-z]+", key):
        sys.exit("인증키에 공백이나 다른 글자가 섞여 있습니다. 키만 다시 복사해 넣어 주세요. 기존 파일은 유지합니다.")
    return key


def fetch(key, service, year, start, only_apt=False):
    """1,000건 한 쪽을 받아 (전체 건수, 행)을 돌려준다."""
    # 주소에 인증키가 있으므로 오류에는 주소를 남기지 않는다
    where = f"{service} {year}년 {start}번째부터"
    url = f"{API}/{key}/json/{service}/{start}/{start + 999}/{year}/{GU_CODE}/" + ("/".join([Q(GU), DONG_CODE, "%20", "%20", "%20", "%20", Q(RAW_APT)]) + "/" if only_apt else "")
    for attempt in range(4):
        try:
            with urllib.request.urlopen(url, timeout=40) as r:
                d = json.loads(r.read())
            break
        except (OSError, ValueError) as e:
            if attempt == 3:
                raise RuntimeError(f"{where}: {type(e).__name__}") from None
            time.sleep(2 ** attempt)
    if service in d:
        return d[service]["list_total_count"], d[service]["row"]
    res = d.get("RESULT", {})
    if res.get("CODE") == "INFO-200":  # 자료 없음
        return 0, []
    raise RuntimeError(f"{where}: {res.get('CODE')} {res.get('MESSAGE')}")


def to_row(x, service):
    t = lambda k: str(x.get(k) or "").strip().replace("null", "")
    num = lambda k: (lambda v: int(v) if v == int(v) else v)(float(t(k).replace(",", "") or 0))
    sale, d = service == SALE, t("CTRT_DAY")
    rent = 0 if sale else num("RTFE")
    mine = t("STDG_NM") == DONG and t("BLDG_NM") == RAW_APT
    # 순서는 부동산.html의 F 배열과 같아야 한다
    return ["매매" if sale else "월세" if rent else "전세", GU, t("STDG_NM"), APT if mine else t("BLDG_NM"),
            num("ARCH_AREA" if sale else "RENT_AREA"), f"{d[:4]}-{d[4:6]}-{d[6:8]}", num("THING_AMT" if sale else "GRFE"), rent,
            num("FLR"), 1 if sale and t("RTRCN_DAY") else 0, t("DCLR_SE" if sale else "NEW_UPDT_YN"), num("ARCH_YR")]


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
        print("::warning::SEOUL_KEY가 없거나 쓰지 않아 저장된 데이터로 배포합니다. 실거래가는 갱신되지 않았습니다.")
        return
    cut = (now - timedelta(days=OTHER_DAYS)).strftime("%Y-%m-%d")
    years = range(FULL_FROM, now.year + 1)
    # 기본 단지는 이름으로 한 번에 받는다. 구 전체는 쪽을 나눠 받는 동안 순서가 바뀌어 일부가 빠질 수 있다
    apt_jobs = [(s, y) for s in (SALE, RENT) for y in years]
    gu_jobs = [(s, y) for s in (SALE, RENT) for y in years if y >= int(cut[:4])]
    with ThreadPoolExecutor(6) as ex:
        apt = list(ex.map(lambda j: fetch(key, *j, 1, True), apt_jobs))
        first = list(ex.map(lambda j: fetch(key, *j, 1), gu_jobs))
        rest = [(*j, i) for j, (n, _) in zip(gu_jobs, first) for i in range(1001, n + 1, 1000)]
        more = list(ex.map(lambda a: fetch(key, *a), rest))
    for j, (n, r) in zip(apt_jobs, apt):
        if n != len(r):
            raise RuntimeError(f"{APT} {j[1]}년: {n}건 중 {len(r)}건만 받음")
    if sum(n for n, _ in first) > sum(len(r) for _, r in first + more):
        raise RuntimeError("송파구 전체 거래를 끝까지 받지 못함")

    def rows_of(jobs, parts):
        return [to_row(x, j[0]) for j, (_, r) in zip(jobs, parts) for x in r
                if x.get("BLDG_USG") == "아파트" and re.fullmatch(r"\d{8}", str(x.get("CTRT_DAY")))]

    rows = rows_of(apt_jobs, apt) + [r for r in rows_of(gu_jobs, first) + rows_of(rest, more) if r[3] != APT and r[5] >= cut]
    # 원자료에 같은 전월세가 두 번 들어 있어(2024~2025년) 모든 값이 같으면 한 건으로 본다.
    # 다른 단지의 매매도 쪽을 나눠 받으며 겹칠 수 있어 함께 정리한다
    seen, uniq = set(), []
    for r in rows:
        k = tuple(r)
        if k in seen and (r[0] != "매매" or r[3] != APT):
            continue
        seen.add(k)
        uniq.append(r)
    dup, rows = len(rows) - len(uniq), uniq
    mine = sum(r[3] == APT for r in rows)
    if not mine:
        raise RuntimeError("기본 단지 거래를 찾지 못함")
    rows.sort(key=lambda r: (r[5], r[2], r[3], str(r)))
    html = (HERE / "부동산.html").read_text(encoding="utf-8")
    data = json.dumps({"savedAt": int(now.timestamp() * 1000), "source": SOURCE, "rows": rows}, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
    html, n = re.subn(r'(<script id="embedded" type="application/json">).*?(</script>)', lambda m: m[1] + data + m[2], html, count=1, flags=re.S)
    if n != 1:
        sys.exit("부동산.html에서 데이터를 넣을 자리를 찾지 못했습니다.")
    write_site(out, html)
    print(f"{len(rows):,}건 저장 ({APT} {mine}건, 중복 {dup:,}건 정리), 가장 최근 계약일 {rows[-1][5]}")


if __name__ == "__main__":
    try:
        main()
    except RuntimeError as e:
        sys.exit(f"갱신 실패, 기존 파일 유지: {e}")
