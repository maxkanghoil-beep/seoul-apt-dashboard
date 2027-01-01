#!/usr/bin/env python3
"""update.py 목 응답 단위 테스트. 실행: python3 -m unittest discover -s tests"""
import http.client
import contextlib, gzip, importlib.util, io, json, os, re, sys, tempfile, unittest
import xml.etree.ElementTree as ET
from datetime import date, datetime, timezone, timedelta
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import update

KST = timezone(timedelta(hours=9))

SALE_NEW = {"RCPT_YR": "2026", "CGG_CD": "11710", "CGG_NM": "송파구", "STDG_CD": "10300", "STDG_NM": "가락동",
            "BLDG_NM": "송파성원상떼빌", "CTRT_DAY": "20261221", "THING_AMT": "124000", "ARCH_AREA": 90.7,
            "FLR": 7.0, "RTRCN_DAY": "", "ARCH_YR": "2006", "BLDG_USG": "아파트", "DCLR_SE": "중개거래"}
SALE_OLD = {"ACC_YEAR": "2022", "SGG_NM": "송파구", "BJDONG_NM": "가락동", "BLDG_NM": "송파성원상떼빌",
            "DEAL_YMD": "20220315", "OBJ_AMT": "98,000", "BLDG_AREA": "101.52", "FLOOR": "12",
            "CNTL_YMD": "20220401", "BUILD_YEAR": "2006", "HOUSE_TYPE": "아파트", "REQ_GBN": "직거래"}
RENT_NEW_JEONSE = {"RCPT_YR": "2026", "CGG_NM": "송파구", "STDG_NM": "가락동", "BLDG_NM": "송파성원상떼빌",
                   "CTRT_DAY": "20261201", "RENT_SE": "전세", "RENT_AREA": 90.0, "GRFE": "67000", "RTFE": "0",
                   "FLR": 10.0, "ARCH_YR": "2006", "BLDG_USG": "아파트", "NEW_UPDT_YN": "신규"}
RENT_NEW_WOLSE = {"CGG_NM": "송파구", "STDG_NM": "가락동", "BLDG_NM": "송파성원상떼빌", "CTRT_DAY": "20260901",
                  "RENT_SE": "월세", "RENT_AREA": 101.0, "GRFE": "10000", "RTFE": "250", "FLR": 4.0,
                  "ARCH_YR": "2006", "BLDG_USG": "아파트", "NEW_UPDT_YN": "갱신"}
RENT_OLD = {"ACC_YEAR": "2023", "SGG_NM": "송파구", "BJDONG_NM": "가락동", "BLDG_NM": "테스트아파트",
            "CNTRCT_DE": "20230115", "RENT_GBN": "월세", "RENT_AREA": 39.0, "RENT_GTN": "3000", "RENT_FEE": "62",
            "FLR_NO": "3", "HOUSE_GBN_NM": "아파트", "NEW_RON_SECD": "갱신", "BUILD_YEAR": "2004"}


class FakeResp:
    def __init__(self, payload):
        self.payload = payload

    def read(self):
        return self.payload

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def envelope(service, rows, total, code="INFO-000", msg="정상 처리되었습니다"):
    return {service: {"list_total_count": total, "RESULT": {"CODE": code, "MESSAGE": msg}, "row": rows}}


def load_report():
    spec = importlib.util.spec_from_file_location("report", ROOT / ".claude" / "skills" / "apt-new-deals" / "report.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class SeoulSaleRowTest(unittest.TestCase):
    def test_new_schema_apartment(self):
        row = update.to_seoul_sale_row(SALE_NEW, "송파구")
        self.assertEqual(row, ["매매", "송파구", "가락동", "송파성원상떼빌", 90.7, "2026-12-21", 124000, 0, 7, 0, "중개거래", 2006])

    def test_old_schema_cancelled(self):
        row = update.to_seoul_sale_row(SALE_OLD, "송파구")
        self.assertEqual(row, ["매매", "송파구", "가락동", "송파성원상떼빌", 101.52, "2022-03-15", 98000, 0, 12, 1, "직거래", 2006])

    def test_new_schema_cancelled_and_rtrcn(self):
        item = dict(SALE_NEW, RTRCN_DAY="20261230")
        self.assertEqual(update.to_seoul_sale_row(item, "송파구")[9], 1)

    def test_non_apartment_skipped(self):
        for usage in ("오피스텔", "연립다세대", "단독다가구", ""):
            item = dict(SALE_NEW, BLDG_USG=usage)
            self.assertIsNone(update.to_seoul_sale_row(item, "송파구"))

    def test_empty_fields_skipped(self):
        self.assertIsNone(update.to_seoul_sale_row(dict(SALE_NEW, CTRT_DAY=""), "송파구"))
        self.assertIsNone(update.to_seoul_sale_row(dict(SALE_NEW, THING_AMT="0"), "송파구"))

    def test_raw_name_becomes_display_name(self):
        row = update.to_seoul_sale_row(dict(SALE_NEW, BLDG_NM="성원상떼빌", STDG_NM="가락동"), "송파구")
        self.assertEqual(row[3], "송파성원상떼빌")
        other = update.to_seoul_sale_row(dict(SALE_NEW, BLDG_NM="성원상떼빌", STDG_NM="문정동"), "송파구")
        self.assertEqual(other[3], "성원상떼빌")


class SeoulRentRowTest(unittest.TestCase):
    def test_jeonse(self):
        row = update.to_seoul_rent_row(RENT_NEW_JEONSE, "송파구")
        self.assertEqual(row, ["전세", "송파구", "가락동", "송파성원상떼빌", 90, "2026-12-01", 67000, 0, 10, 0, "신규", 2006])

    def test_wolse(self):
        row = update.to_seoul_rent_row(RENT_NEW_WOLSE, "송파구")
        self.assertEqual(row, ["월세", "송파구", "가락동", "송파성원상떼빌", 101, "2026-09-01", 10000, 250, 4, 0, "갱신", 2006])

    def test_old_schema(self):
        row = update.to_seoul_rent_row(RENT_OLD, "송파구")
        self.assertEqual(row, ["월세", "송파구", "가락동", "테스트아파트", 39, "2023-01-15", 3000, 62, 3, 0, "갱신", 2004])

    def test_non_apartment_skipped(self):
        self.assertIsNone(update.to_seoul_rent_row(dict(RENT_NEW_JEONSE, BLDG_USG="연립다세대"), "송파구"))
        self.assertIsNone(update.to_seoul_rent_row(dict(RENT_OLD, HOUSE_GBN_NM="단독다가구"), "송파구"))

    def test_jeonse_ignores_monthly(self):
        row = update.to_seoul_rent_row(dict(RENT_NEW_JEONSE, RTFE="5"), "송파구")
        self.assertEqual(row[0], "전세")
        self.assertEqual(row[7], 0)

    def test_raw_name_becomes_display_name(self):
        row = update.to_seoul_rent_row(dict(RENT_NEW_JEONSE, BLDG_NM="성원상떼빌", STDG_NM="가락동"), "송파구")
        self.assertEqual(row[3], "송파성원상떼빌")


class SeoulPageTest(unittest.TestCase):
    def test_url_and_parse(self):
        body = envelope(update.SEOUL_SALE, [SALE_NEW, dict(SALE_NEW, BLDG_USG="오피스텔")], 2)
        with mock.patch("urllib.request.urlopen", return_value=FakeResp(json.dumps(body).encode())) as m:
            rows, total = update.seoul_page(update.SEOUL_SALE, "KEY", "11710", 2026, 1, 1000)
        self.assertEqual(m.call_args[0][0], "http://openapi.seoul.go.kr:8088/KEY/json/tbLnOpendataRtmsV/1/1000/2026/11710/")
        self.assertEqual(len(rows), 2)
        self.assertEqual(total, 2)

    def test_rent_url(self):
        body = envelope(update.SEOUL_RENT, [RENT_NEW_JEONSE], 1)
        with mock.patch("urllib.request.urlopen", return_value=FakeResp(json.dumps(body).encode())) as m:
            rows, total = update.seoul_page(update.SEOUL_RENT, "KEY", "11710", 2025, 1001, 2000)
        self.assertEqual(m.call_args[0][0], "http://openapi.seoul.go.kr:8088/KEY/json/tbLnOpendataRentV/1001/2000/2025/11710/")
        self.assertEqual(total, 1)

    def test_info_200_json_is_empty(self):
        body = {"RESULT": {"CODE": "INFO-200", "MESSAGE": "해당하는 데이터가 없습니다."}}
        with mock.patch("urllib.request.urlopen", return_value=FakeResp(json.dumps(body).encode())):
            self.assertEqual(update.seoul_page(update.SEOUL_SALE, "KEY", "11710", 2006, 1, 1000), ([], 0))

    def test_info_200_xml_is_empty(self):
        xml = b"<?xml version='1.0' encoding='UTF-8'?><RESULT><CODE>INFO-200</CODE><MESSAGE>no data</MESSAGE></RESULT>"
        with mock.patch("urllib.request.urlopen", return_value=FakeResp(xml)):
            self.assertEqual(update.seoul_page(update.SEOUL_SALE, "KEY", "11710", 2006, 1, 1000), ([], 0))

    def test_broken_response_is_retried(self):
        good = json.dumps(envelope(update.SEOUL_SALE, [SALE_NEW], 1)).encode()
        with mock.patch("urllib.request.urlopen", side_effect=[FakeResp(good[:50]), http.client.IncompleteRead(b""), FakeResp(good)]) as m, mock.patch("time.sleep") as z:
            rows, total = update.seoul_page(update.SEOUL_SALE, "KEY", "11710", 2026, 1, 1000)
        self.assertEqual((len(rows), total, m.call_count), (1, 1, 3))
        self.assertEqual([c[0][0] for c in z.call_args_list], [1, 2])

    def test_broken_response_fails_after_four_tries(self):
        with mock.patch("urllib.request.urlopen", side_effect=lambda *a, **k: FakeResp(b"{broken")) as m, mock.patch("time.sleep"):
            with self.assertRaises(RuntimeError) as ctx:
                update.seoul_page(update.SEOUL_SALE, "SECRETKEY", "11710", 2026, 1, 1000)
        self.assertEqual(m.call_count, 4)
        self.assertNotIn("SECRETKEY", str(ctx.exception))

    def test_info_100_raises_without_key(self):
        for payload in (json.dumps({"RESULT": {"CODE": "INFO-100", "MESSAGE": "인증키가 유효하지 않습니다."}}).encode(),
                        b"<RESULT><CODE>INFO-100</CODE><MESSAGE>bad key</MESSAGE></RESULT>"):
            with mock.patch("urllib.request.urlopen", return_value=FakeResp(payload)):
                with self.assertRaises(RuntimeError) as ctx:
                    update.seoul_page(update.SEOUL_SALE, "SECRETKEY", "11710", 2026, 1, 1000)
            self.assertIn("INFO-100", str(ctx.exception))
            self.assertNotIn("SECRETKEY", str(ctx.exception))

    def test_error_code_raises(self):
        body = {"RESULT": {"CODE": "ERROR-337", "MESSAGE": "이용 한도를 초과했습니다."}}
        with mock.patch("urllib.request.urlopen", return_value=FakeResp(json.dumps(body).encode())):
            with self.assertRaises(RuntimeError):
                update.seoul_page(update.SEOUL_SALE, "KEY", "11710", 2026, 1, 1000)


class SeoulPagingAndDedupTest(unittest.TestCase):
    def test_pagination_uses_total_count(self):
        pages = [([{"n": i} for i in range(update.PAGE)], 1500), ([{"n": i} for i in range(500)], 1500)]
        with mock.patch.object(update, "seoul_page", side_effect=pages) as m:
            rows = update.seoul_fetch(update.SEOUL_SALE, "KEY", "11710", 2026)
        self.assertEqual(len(rows), 1500)
        self.assertEqual([c[0][4] for c in m.call_args_list], [1, 1 + update.PAGE])

    def test_pagination_stops_on_short_page(self):
        pages = [([{} for _ in range(update.PAGE)], 99999), ([{} for _ in range(10)], 99999)]
        with mock.patch.object(update, "seoul_page", side_effect=pages) as m:
            rows = update.seoul_fetch(update.SEOUL_SALE, "KEY", "11710", 2026)
        self.assertEqual(len(rows), update.PAGE + 10)
        self.assertEqual(m.call_count, 2)

    def test_pagination_empty_first_page(self):
        with mock.patch.object(update, "seoul_page", return_value=([], 0)):
            self.assertEqual(update.seoul_fetch(update.SEOUL_SALE, "KEY", "11710", 2006), [])

    def test_dedup_and_sort(self):
        a = ["매매", "송파구", "가락동", "A", 84, "2026-01-01", 100000, 0, 3, 0, "중개거래", 2006]
        b = ["전세", "송파구", "가락동", "A", 84, "2026-02-01", 50000, 0, 5, 0, "신규", 2006]
        out = update.dedup_rows([a, a, b, a])
        self.assertEqual(out, [b, a])

    def test_collect_seoul_filters_and_dedups(self):
        def fake_fetch(service, key, gu, year):
            if service == update.SEOUL_SALE:
                return [SALE_NEW, dict(SALE_NEW), dict(SALE_NEW, BLDG_USG="오피스텔")] if year == 2026 else []
            return [RENT_NEW_JEONSE, dict(RENT_NEW_JEONSE, BLDG_USG="단독다가구")]

        with mock.patch.object(update, "seoul_fetch", side_effect=fake_fetch), \
                mock.patch.object(update, "seoul_fetch_apt", side_effect=lambda s, k, y: fake_fetch(s, k, "11710", y)):
            rows = update.collect_seoul("KEY", ["11710"], [2025, 2026], [2026, 2027])
        self.assertEqual(len(rows), 2)
        self.assertEqual({r[0] for r in rows}, {"매매", "전세"})
        self.assertEqual(rows[0][5], "2026-12-21")  # 최근 계약일 순

    def test_collect_seoul_recovers_default_apt(self):
        """구 전체에서 빠진 기본 단지 거래를 이름 조회로 채운다."""
        lost = dict(SALE_NEW, BLDG_NM="성원상떼빌", CTRT_DAY="20261220")
        with mock.patch.object(update, "seoul_fetch", return_value=[SALE_NEW]), \
                mock.patch.object(update, "seoul_fetch_apt", return_value=[SALE_NEW, lost]):
            rows = update.collect_seoul("KEY", ["11710"], [2026], [])
        self.assertEqual([r[5] for r in rows], ["2026-12-21", "2026-12-20"])

    def test_collect_seoul_default_apt_name_missing_raises(self):
        with mock.patch.object(update, "seoul_fetch", return_value=[SALE_NEW]), \
                mock.patch.object(update, "seoul_fetch_apt", return_value=[]):
            with self.assertRaises(RuntimeError):
                update.collect_seoul("KEY", ["11710"], [2026], [])

    def test_collect_seoul_other_district_skips_default_apt(self):
        with mock.patch.object(update, "seoul_fetch", return_value=[]), \
                mock.patch.object(update, "seoul_fetch_apt") as m:
            update.collect_seoul("KEY", ["11680"], [2026], [2026])
        m.assert_not_called()

    def test_fetch_apt_url_and_count_check(self):
        name = "%EC%84%B1%EC%9B%90%EC%83%81%EB%96%BC%EB%B9%8C"
        body = json.dumps(envelope(update.SEOUL_SALE, [SALE_NEW], 1)).encode()
        with mock.patch("urllib.request.urlopen", return_value=FakeResp(body)) as m:
            self.assertEqual(len(update.seoul_fetch_apt(update.SEOUL_SALE, "KEY", 2026)), 1)
        self.assertTrue(m.call_args[0][0].endswith(f"/2026/11710/%EC%86%A1%ED%8C%8C%EA%B5%AC/10700/%20/%20/%20/%20/{name}/"))
        with mock.patch.object(update, "seoul_page", return_value=([SALE_NEW], 2)):
            with self.assertRaises(RuntimeError):
                update.seoul_fetch_apt(update.SEOUL_SALE, "KEY", 2026)

    def test_merged_default_apt_keeps_sent_baseline(self):
        """구 전체 결과 + 이름 직접 조회 결과를 합쳐도 겹친 거래가 #2 키를 만들지 않는다(현재 배포 기본 단지 112건 기준)."""
        template = (ROOT / "부동산.html").read_text(encoding="utf-8")
        m = re.search(r'<script id="embedded" type="application/json">(.*?)</script>', template, re.S)
        rows_all = json.loads(m[1])["rows"]
        mine = [r for r in rows_all if r[3] == "송파성원상떼빌"]
        sent = set(json.loads((ROOT / "data" / "sent.json").read_text(encoding="utf-8"))["sent"])
        report = load_report()
        # collect_seoul이 하는 것처럼 구 전체 + 이름 직접 조회 결과를 합쳤을 때
        merged = update.dedup_rows(list(rows_all) + list(mine))
        self.assertEqual(len(merged), len(rows_all))  # 겹친 기본 단지 거래는 하나로 합쳐진다
        live = [dict(zip(report.FIELDS, r)) for r in merged if r[3] == "송파성원상떼빌" and not r[9]]
        keys = report.keyed(live)
        self.assertEqual(len(live), 112)
        self.assertEqual(set(keys), sent)
        self.assertTrue(all(k.endswith("#1") for k in keys))

class KeepOldAptTest(unittest.TestCase):
    """해가 바뀌어 서울 API가 가장 오래된 해를 빼도 기본 단지의 예전 거래는 남는다."""
    def row(self, date, apt=update.APT, cancel=0, kind="매매"):
        return [kind, "송파구", "가락동", apt, 99.6, date, 100500, 0, 5, cancel, "중개거래", 2006]

    def page(self, rows):
        return '<script id="embedded" type="application/json">' + json.dumps({"rows": rows}, ensure_ascii=False) + "</script>"

    def test_fills_only_old_default_apt_rows(self):
        new = [self.row("2026-09-09")]
        stored = [self.row("2024-10-15"), self.row("2025-03-01"), self.row("2024-10-16", apt="다른단지")]
        rows, n = update.keep_old_apt(new, self.page(stored), 2025)
        self.assertEqual(n, 1)
        self.assertEqual([r[5] for r in rows], ["2026-09-09", "2024-10-15"])

    def test_received_row_wins(self):
        got = [self.row("2024-12-30", cancel=1)]
        rows, n = update.keep_old_apt(got, self.page([self.row("2024-12-30")]), 2025)
        self.assertEqual((rows, n), (got, 0))

    def test_page_without_data_is_ignored(self):
        got = [self.row("2026-09-09")]
        for html in ("", '<script id="embedded" type="application/json"></script>'):
            self.assertEqual(update.keep_old_apt(got, html, 2025), (got, 0))

    def test_stored_page_still_has_2024(self):
        html = (update.HERE / "부동산.html").read_text(encoding="utf-8")
        self.assertEqual(update.keep_old_apt([], html, 2025)[1], 31)


class HtmlInjectionTest(unittest.TestCase):
    def setUp(self):
        self.template = (ROOT / "부동산.html").read_text(encoding="utf-8")
        self.rows = [update.to_seoul_sale_row(SALE_NEW, "송파구"), update.to_seoul_rent_row(RENT_NEW_JEONSE, "송파구")]

    def test_inject_and_report_compatible(self):
        saved_at = int(datetime(2026, 12, 23, 5, 30, tzinfo=KST).timestamp() * 1000)
        html = update.inject_html(self.template, self.rows, saved_at, update.SEOUL_SOURCE)
        m = re.search(r'<script id="embedded" type="application/json">(.*?)</script>', html, re.S)
        data = json.loads(m[1])
        self.assertEqual(data["savedAt"], saved_at)
        self.assertEqual(data["source"], update.SEOUL_SOURCE)
        self.assertEqual(data["rows"], self.rows)
        self.assertNotIn("partial", data)
        self.assertIn('const F=', html)  # 템플릿 나머지 보존

        report = load_report()
        saved, mine, source = report.load(html)
        self.assertIsNotNone(saved)
        self.assertEqual(source, update.SEOUL_SOURCE)
        self.assertEqual(len(mine), 2)
        self.assertEqual({r["type"] for r in mine}, {"매매", "전세"})
        # report.py 의 분석 함수까지 12필드 행으로 문제없이 돌아간다
        a = report.analyse(mine, date(2026, 12, 23))
        self.assertEqual(len(a["change"]), 2)

    def test_inject_escapes_script_close(self):
        row = list(self.rows[0])
        row[3] = "</script><b>x</b>"
        html = update.inject_html(self.template, [row], 0)
        self.assertNotIn("</script><b>", html)
        m = re.search(r'<script id="embedded" type="application/json">(.*?)</script>', html, re.S)
        self.assertEqual(json.loads(m[1])["rows"][0][3], "</script><b>x</b>")

    def test_inject_missing_slot_exits(self):
        with self.assertRaises(SystemExit):
            update.inject_html("<html></html>", self.rows, 0)


class MolitFallbackTest(unittest.TestCase):

    def test_to_row_sale(self):
        item = ET.fromstring("<item><dealYear>2026</dealYear><dealMonth>12</dealMonth><dealDay>1</dealDay>"
                            "<umdNm>가락동</umdNm><aptNm>송파성원상떼빌</aptNm><excluUseAr>90.7</excluUseAr>"
                            "<dealAmount>124,000</dealAmount><floor>7</floor><dealingGbn>중개거래</dealingGbn>"
                            "<buildYear>2006</buildYear></item>")
        self.assertEqual(update.to_row(item, update.SALE, "송파구"),
                         ["매매", "송파구", "가락동", "송파성원상떼빌", 90.7, "2026-12-01", 124000, 0, 7, 0, "중개거래", 2006])

    def test_to_row_rent(self):
        item = ET.fromstring("<item><dealYear>2026</dealYear><dealMonth>11</dealMonth><dealDay>3</dealDay>"
                            "<umdNm>가락동</umdNm><aptNm>송파성원상떼빌</aptNm><excluUseAr>101</excluUseAr>"
                            "<deposit>10000</deposit><monthlyRent>250</monthlyRent><floor>4</floor>"
                            "<contractType>갱신</contractType><buildYear>2006</buildYear></item>")
        self.assertEqual(update.to_row(item, update.RENT, "송파구"),
                         ["월세", "송파구", "가락동", "송파성원상떼빌", 101, "2026-11-03", 10000, 250, 4, 0, "갱신", 2006])


class BackdataTest(unittest.TestCase):
    def test_districts(self):
        self.assertEqual(len(update.parse_districts("all")), 25)
        self.assertIn("11710", update.parse_districts("all"))
        self.assertEqual(update.parse_districts("송파구,11680"), ["11710", "11680"])
        self.assertEqual(update.parse_districts("송파"), ["11710"])
        with self.assertRaises(SystemExit):
            update.parse_districts("99999")

    def test_run_backdata_writes_gzip_and_manifest(self):
        def fake_collect(key, districts, sale_years, rent_years, workers=4):
            code = districts[0]
            if code == "11710":
                return [update.to_seoul_sale_row(SALE_NEW, "송파구"), update.to_seoul_rent_row(RENT_NEW_JEONSE, "송파구")]
            return [update.to_seoul_sale_row(dict(SALE_NEW, CGG_NM="강남구", STDG_NM="역삼동", BLDG_NM="강남아파트"), "강남구")]

        now = datetime(2026, 12, 23, 5, 0, tzinfo=KST)
        with tempfile.TemporaryDirectory() as td, mock.patch.object(update, "collect_seoul", side_effect=fake_collect):
            out = Path(td) / "backdata"
            combined = Path(td) / "seoul-all.json.gz"
            manifest = update.run_backdata("KEY", ["11710", "11680"], [2006, 2026], [2024, 2025, 2026],
                                           out, output_json=combined, now=now)
            self.assertEqual(manifest["totalRows"], 3)
            self.assertEqual(manifest["districts"]["11710"]["counts"], {"매매": 1, "전세": 1, "월세": 0})
            self.assertTrue((out / "manifest.json").exists())
            disk = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(disk["districts"]["11680"]["name"], "강남구")
            with gzip.open(out / "11710.json.gz", "rt", encoding="utf-8") as f:
                payload = json.load(f)
            self.assertEqual(len(payload["rows"]), 2)
            self.assertEqual(payload["guName"], "송파구")
            self.assertEqual(payload["saleYears"], [2006, 2026])
            with gzip.open(combined, "rt", encoding="utf-8") as f:
                allp = json.load(f)
            self.assertEqual(len(allp["rows"]), 3)
            self.assertEqual(allp["districts"], ["11710", "11680"])

    def test_run_backdata_plain_output_json(self):
        with tempfile.TemporaryDirectory() as td, \
                mock.patch.object(update, "collect_seoul", return_value=[update.to_seoul_sale_row(SALE_NEW, "송파구")]):
            out = Path(td) / "b"
            plain = Path(td) / "all.json"
            update.run_backdata("KEY", ["11710"], [2026], [2026], out, output_json=plain,
                                now=datetime(2026, 12, 23, tzinfo=KST))
            self.assertEqual(len(json.loads(plain.read_text(encoding="utf-8"))["rows"]), 1)


class CliTest(unittest.TestCase):
    def test_parser_defaults(self):
        p = update.build_parser()
        a = p.parse_args(["site", "--no-key-ok"])
        self.assertEqual(a.cmd, "site")
        self.assertTrue(a.no_key_ok)
        self.assertEqual(a.districts, "11710")
        b = p.parse_args(["backdata"])
        self.assertEqual(b.districts, "all")
        self.assertEqual(b.out_dir, str(update.HERE / "data" / "backdata"))

    def test_cmd_site_with_mock_seoul(self):
        rows = [update.to_seoul_sale_row(SALE_NEW, "송파구"), update.to_seoul_rent_row(RENT_NEW_JEONSE, "송파구")]
        with tempfile.TemporaryDirectory() as td, \
                mock.patch.dict(os.environ, {"SEOUL_OPENAPI_KEY": "KEY"}, clear=False), \
                mock.patch.object(update, "collect_seoul", return_value=rows) as m:
            os.environ.pop("MOLIT_KEY", None)
            update.main(["site", "--districts", "11710", td])
            m.assert_called_once()
            self.assertEqual(m.call_args[0][1], ["11710"])
            written = (Path(td) / "부동산.html").read_text(encoding="utf-8")
            self.assertIn("송파성원상떼빌", written)
            self.assertIn('"source":"서울 열린데이터광장 부동산 실거래가"', written)
            self.assertTrue((Path(td) / "index.html").exists())

    def test_cmd_site_accepts_legacy_seoul_key_name(self):
        rows = [update.to_seoul_sale_row(SALE_NEW, "송파구")]
        with tempfile.TemporaryDirectory() as td, \
                mock.patch.dict(os.environ, {"SEOUL_OPENAPI_KEY": "", "SEOUL_KEY": "LEGACYKEY123", "MOLIT_KEY": ""}, clear=False), \
                mock.patch.object(update, "collect_seoul", return_value=rows) as cs:
            update.main(["site", td])
            self.assertEqual(cs.call_args[0][0], "LEGACYKEY123")

    def test_invalid_seoul_key_exits(self):
        with mock.patch.dict(os.environ, {"SEOUL_OPENAPI_KEY": "bad key!", "SEOUL_KEY": ""}, clear=False):
            with self.assertRaises(SystemExit):
                update.get_seoul_key()

    def test_seoul_key_strips_issue_date_suffix(self):
        # 서울 열린데이터광장에서 복사하면 키 뒤에 줄바꿈 없는 공백과 발급일 "(YYYY/MM/DD)"가 붙어 온다
        for raw, want in [("SKEY123\u00a0(2026/12/23)", "SKEY123"),
                          ("SKEY123 (2026-12-23)", "SKEY123"),
                          ("SKEY123", "SKEY123")]:
            with mock.patch.dict(os.environ, {"SEOUL_OPENAPI_KEY": raw, "SEOUL_KEY": ""}, clear=False):
                self.assertEqual(update.get_seoul_key(), want)

    def test_seoul_key_still_rejects_other_junk(self):
        for raw in ["SKEY 123", "SKEY123\u00a0(2026/12/23) x", "키 (2026/12/23)", "SKEY123 (2026/12)"]:
            with mock.patch.dict(os.environ, {"SEOUL_OPENAPI_KEY": raw, "SEOUL_KEY": ""}, clear=False):
                with self.assertRaises(SystemExit):
                    update.get_seoul_key()

    def test_cmd_site_no_key_ok_keeps_stored(self):
        with tempfile.TemporaryDirectory() as td, \
                mock.patch.dict(os.environ, {"SEOUL_OPENAPI_KEY": "", "SEOUL_KEY": "", "MOLIT_KEY": ""}, clear=False), \
                mock.patch.object(update, "collect_seoul") as m:
            update.main(["site", "--no-key-ok", td])
            m.assert_not_called()
            self.assertEqual((Path(td) / "부동산.html").read_text(encoding="utf-8"),
                             (ROOT / "부동산.html").read_text(encoding="utf-8"))

    def test_cmd_site_prefers_seoul_over_molit(self):
        rows = [update.to_seoul_sale_row(SALE_NEW, "송파구")]
        with tempfile.TemporaryDirectory() as td, \
                mock.patch.dict(os.environ, {"SEOUL_OPENAPI_KEY": "SKEY", "MOLIT_KEY": "MKEY"}, clear=False), \
                mock.patch.object(update, "collect_seoul", return_value=rows) as cs, \
                mock.patch.object(update, "collect_molit") as cm:
            update.main(["site", td])
            cs.assert_called_once()
            cm.assert_not_called()

    def test_cmd_site_ignores_bad_molit_key_with_seoul_key(self):
        rows = [update.to_seoul_sale_row(SALE_NEW, "송파구")]
        with tempfile.TemporaryDirectory() as td, \
                mock.patch.dict(os.environ, {"SEOUL_OPENAPI_KEY": "", "SEOUL_KEY": "SKEY", "MOLIT_KEY": "키가 아닌 문구"}, clear=False), \
                mock.patch.object(update, "collect_seoul", return_value=rows):
            update.main(["site", td])
            self.assertTrue((Path(td) / "부동산.html").exists())

    def test_cmd_site_ignores_bad_molit_key_with_seoul_openapi_key(self):
        rows = [update.to_seoul_sale_row(SALE_NEW, "송파구")]
        with tempfile.TemporaryDirectory() as td, \
                mock.patch.dict(os.environ, {"SEOUL_OPENAPI_KEY": "SKEY", "SEOUL_KEY": "", "MOLIT_KEY": "잘못된 한글 문구"}, clear=False), \
                mock.patch.object(update, "get_molit_key") as gm, \
                mock.patch.object(update, "collect_seoul", return_value=rows) as cs, \
                mock.patch.object(update, "collect_molit") as cm:
            update.main(["site", td])
            cs.assert_called_once()
            cm.assert_not_called()
            gm.assert_not_called()  # MOLIT_KEY와 인증키.txt는 읽거나 검사하지 않는다
            written = (Path(td) / "부동산.html").read_text(encoding="utf-8")
            self.assertIn('"source":"서울 열린데이터광장 부동산 실거래가"', written)

    def test_get_molit_key_ignored_without_reading_file_when_seoul_key_set(self):
        with tempfile.TemporaryDirectory() as td:
            (Path(td) / "인증키.txt").write_text("잘못된 한글 문구", encoding="utf-8")
            with mock.patch.dict(os.environ, {"SEOUL_OPENAPI_KEY": "SKEY", "SEOUL_KEY": "", "MOLIT_KEY": "잘못된 한글 문구"}, clear=False), \
                    mock.patch.object(update, "HERE", Path(td)):
                self.assertEqual(update.get_molit_key(), "")
            # MOLIT_KEY가 비어 있어도 인증키.txt(공백 포함 문구)를 읽어 검사하지 않는다
            with mock.patch.dict(os.environ, {"SEOUL_OPENAPI_KEY": "SKEY", "SEOUL_KEY": "", "MOLIT_KEY": ""}, clear=False), \
                    mock.patch.object(update, "HERE", Path(td)):
                self.assertEqual(update.get_molit_key(), "")

    def test_invalid_molit_key_still_checked_on_fallback(self):
        with tempfile.TemporaryDirectory() as td, \
                mock.patch.dict(os.environ, {"SEOUL_OPENAPI_KEY": "", "SEOUL_KEY": "", "MOLIT_KEY": "잘못된 한글 문구"}, clear=False), \
                mock.patch.object(update, "HERE", Path(td)):
            with self.assertRaises(SystemExit):
                update.get_molit_key()

    def test_cmd_site_falls_back_to_molit(self):
        rows = [["매매", "송파구", "가락동", "송파성원상떼빌", 90.7, "2026-12-21", 124000, 0, 7, 0, "중개거래", 2006]]
        with tempfile.TemporaryDirectory() as td, \
                mock.patch.dict(os.environ, {"SEOUL_OPENAPI_KEY": "", "SEOUL_KEY": "", "MOLIT_KEY": "MKEY"}, clear=False), \
                mock.patch.object(update, "collect_seoul") as cs, \
                mock.patch.object(update, "collect_molit", return_value=rows) as cm:
            update.main(["site", td])
            cs.assert_not_called()
            cm.assert_called_once()
            written = (Path(td) / "부동산.html").read_text(encoding="utf-8")
            self.assertIn('"source":"국토교통부 실거래가"', written)

    def test_cmd_backdata_requires_seoul_key(self):
        with mock.patch.dict(os.environ, {"SEOUL_OPENAPI_KEY": "", "SEOUL_KEY": ""}, clear=False):
            with self.assertRaises(SystemExit):
                update.main(["backdata"])


class ReportMailTest(unittest.TestCase):
    def test_make_mail_has_web_link_and_no_html_attachment(self):
        report = load_report()
        rows = [dict(zip(report.FIELDS, update.to_seoul_sale_row(SALE_NEW, "송파구")))]
        saved = datetime(2026, 12, 23, 5, 30, tzinfo=KST)
        a = report.analyse(rows, date(2026, 12, 23))
        body = report.make_mail(rows, [], a, saved, "2024.01", update.SEOUL_SOURCE)
        self.assertIn(f'href="{report.SITE}"', body)
        self.assertIn(report.SITE, body)
        self.assertIn("PPTX", body)
        self.assertNotIn("부동산.html", body)

    def test_check_attaches_only_pptx(self):
        report = load_report()
        template = (ROOT / "부동산.html").read_text(encoding="utf-8")
        rows = [update.to_seoul_sale_row(SALE_NEW, "송파구")]
        html = update.inject_html(template, rows, int(datetime.now(KST).timestamp() * 1000), update.SEOUL_SOURCE)
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            html_path = td / "source.html"
            html_path.write_text(html, encoding="utf-8")
            state = td / "sent.json"
            state.write_text(json.dumps({"updated": "2026-12-22", "sent": []}), encoding="utf-8")
            out = td / "out"
            buf = io.StringIO()
            with mock.patch.object(sys, "argv", ["report.py", "check", "--out", str(out), "--html", str(html_path), "--state", str(state)]), \
                    contextlib.redirect_stdout(buf):
                report.main()
            res = json.loads(buf.getvalue().strip().splitlines()[-1])
            self.assertEqual(res["status"], "new")
            self.assertEqual(res["link"], report.SITE)
            self.assertEqual([Path(f).suffix for f in res["attachments"]], [".pptx", ".txt"])
            self.assertTrue(res["attachments"][0].endswith(".pptx"))
            self.assertFalse((out / "부동산.html").exists())
            mail = (out / "mail.html").read_text(encoding="utf-8")
            self.assertIn(f'href="{report.SITE}"', mail)
            self.assertNotIn("부동산.html", mail)

    def run_check(self, td, days=0, sent=None, checked=None, items=(), rows=None, extra=None):
        """상태별 결과를 만든다. sent가 None이면 모든 거래를 이미 보낸 것으로 둔다."""
        report, td = load_report(), Path(td)
        now = datetime.now(KST)
        rows = rows if rows is not None else [update.to_seoul_sale_row(SALE_NEW, "송파구")]
        page = td / "p.html"
        html = update.inject_html((ROOT / "부동산.html").read_text(encoding="utf-8"), rows, int((now - timedelta(days=days)).timestamp() * 1000), update.SEOUL_SOURCE)
        data = json.dumps({"checked": checked or now.date().isoformat(), "items": list(items)}, ensure_ascii=False)
        page.write_text(report.notices.SLOT.sub(lambda m: m[1] + data + m[3], html), encoding="utf-8")
        state = td / "s.json"
        live = [dict(zip(report.FIELDS, r)) for r in rows]
        state.write_text(json.dumps({"sent": list(report.keyed(live)) if sent is None else sent}), encoding="utf-8")
        buf = io.StringIO()
        with mock.patch.object(sys, "argv", ["report.py", "check", "--out", str(td / "o"), "--html", str(page), "--notices", str(page), "--state", str(state)] + (["--extra", str(extra)] if extra else [])), contextlib.redirect_stdout(buf):
            report.main()
        res = json.loads(buf.getvalue().strip().splitlines()[-1])
        self.assertEqual(res["subject"], f"부동산 리포트 ({now.date().isoformat()}) 클로드")
        return res, Path(res["mail"]).read_text(encoding="utf-8")

    def notice(self, **k):
        return {"name": "가나 아파트", "gu": "송파구", "place": "가락동", "type": "민영", "size": "", "posted": "2026-12-01", "start": "", "end": "2099-01-01",
                "when": "접수", "cond": "", "src": "청약홈 원문", "url": "https://a.kr/", **k}

    def test_none_still_makes_mail_and_pptx(self):
        with tempfile.TemporaryDirectory() as td:
            res, mail = self.run_check(td, items=[self.notice(mailed="2026-12-02")])
            self.assertEqual((res["status"], res["count"]), ("none", 0))
            self.assertLess(Path(res["attachments"][0]).stat().st_size, 7_500_000)
        self.assertIn('<p style="font-size:19px;margin:0 0 6px;color:#0B4F9C"><b>송파성원상떼빌 신규 거래 변동 없음</b>', mail)
        self.assertNotIn("계약일", mail)  # 최근 거래 표로 채우지 않는다
        for t in ("신규 서울·경기 청약 공고 변동 없음", "가나 아파트", f'href="{load_report().SITE}"'):
            self.assertIn(t, mail)

    def slides(self, res):
        from pptx import Presentation
        out = []
        for s in Presentation(res["attachments"][0]).slides:
            t = [x.text_frame.text for x in s.shapes if x.has_text_frame]
            out.append((s.shapes.title.text_frame.text, " / ".join(t), sum(x.has_table for x in s.shapes)))
        return out

    def test_brief_comes_first_in_mail_and_pptx(self):
        with tempfile.TemporaryDirectory() as td:
            res, mail = self.run_check(td, items=[self.notice(mailed="2026-12-02")])
            sl = self.slides(res)
        self.assertTrue(mail.startswith("<div"))
        order = [mail.index(t) for t in ("3초 결론", "① 오늘 결론", "② 직전 대비:</b> 변동 없음", "③ 내일 할 일", "(1)", "(2)", "(3)", "송파구 우선: 송파구 공고 1건", "내일 공고 예고 (D-1", "margin:0 0 6px;color:#0B4F9C\"><b>송파성원", "대시보드 열기", "진행 중인 서울·경기 청약: 주택 1건 + 참고 0건")]
        self.assertEqual(order, sorted(order))
        self.assertEqual([t for t, _, _ in sl[:3]], ["3초 결론", "01 SUMMARY · 서울·경기 청약", "진행 중인 서울·경기 청약: 주택 1건"])
        self.assertEqual(sl[-1][0], "최근 계약된 거래")
        self.assertIn("송파구 우선: 송파구 공고 1건", sl[0][1])
        summary = next(x for x in sl if x[0] == "송파성원상떼빌 요약")
        self.assertIn("송파성원상떼빌 신규 거래 변동 없음", summary[1])
        self.assertEqual(summary[2], 0)

    def test_pptx_first_slide_has_dashboard_hyperlink(self):
        from pptx import Presentation
        report = load_report()
        with tempfile.TemporaryDirectory() as td:
            res, _ = self.run_check(td, items=[self.notice(mailed="2026-12-02")])
            slide = Presentation(res["attachments"][0]).slides[0]
        runs = [r for sh in slide.shapes if sh.has_text_frame for p in sh.text_frame.paragraphs for r in p.runs]
        self.assertEqual(slide.shapes.title.text_frame.text, "3초 결론")
        self.assertIn((f"대시보드: {report.SITE}", report.SITE), [(r.text, r.hyperlink.address) for r in runs])

    def test_reference_notices_counted_apart(self):
        end = (datetime.now(KST).date() + timedelta(days=1)).isoformat()
        with tempfile.TemporaryDirectory() as td:
            res, mail = self.run_check(td, items=[self.notice(mailed="2026-12-02"), self.notice(name="나라 오피스텔", gu="영등포구", type="오피스텔", end=end, kind="참고")])
            sl, script = self.slides(res), Path(res["attachments"][1]).read_text(encoding="utf-8")
        for t in ("진행 중인 서울·경기 청약: 주택 1건 + 참고 1건", "참고(민간임대·오피스텔) 1건", "신규 서울·경기 청약 공고 변동 없음", "내일 마감하는 공고 없음", "[참고] [마감임박] 나라 오피스텔", "[참고] [마감] 나라 오피스텔"):
            self.assertIn(t, mail)
        self.assertIn("참고(민간임대·오피스텔) 1건", [t for t, _, _ in sl])
        for t in ("- 청약 건수: 주택 1건 + 참고 1건", "- 참고: 나라 오피스텔", "- 청약: 가나 아파트"):
            self.assertIn(t, script)

    def test_notice_links_are_official(self):
        r = load_report()
        d = r.APPLY + "selectAPTLttotPblancDetail.do?houseManageNo=1&pblancNo=1"
        for url, kind, want in ((d, "민영", (d, "상세")), (r.APPLY + "selectAPTLttotPblancListView.do", "민영", (r.APPLY + "selectAPTLttotPblancListView.do", "목록")),
                                (r.LH + "selectWrtancInfo.do?panId=2015&mi=1026", "LH", (r.LH + "selectWrtancInfo.do?panId=2015&mi=1026", "상세")), ("https://news.kr/1", "SH 장기전세", (r.SH, "목록"))):
            self.assertEqual(r.official(self.notice(url=url, type=kind)), want)
        with tempfile.TemporaryDirectory() as td:
            res, _ = self.run_check(td, items=[self.notice(url=d), self.notice(name="다라", type="SH 임대", url="https://news.kr/1"), self.notice(name="마바", kind="참고")])
            self.assertEqual(r.link_count(res["attachments"][0]), [3, 3, 1, 2, 3, 3])
            t = Path(res["attachments"][1]).read_text(encoding="utf-8")
        for x in ("청약 표 총 3행 = 링크 3건 (상세 1건 · 목록 2건)", "연결(3/3건) 확인", "다라 | 목록 | https://www.i-sh.co.kr", "금일 주변 시세 대비 특출 장점 단지 없음"):
            self.assertIn(x, t)
        self.assertNotIn("news.kr", t)

    def test_tomorrow_box_and_gyeonggi(self):
        now = datetime.now(KST).date()
        d = lambda n: (now + timedelta(days=n)).isoformat()
        g = dict(gu="경기 평택시", place="고덕동", mailed="2026-12-02")
        items = [self.notice(name="내일마감", end=d(1), **g), self.notice(name="내일시작", start=d(1), **g), self.notice(name="모레시작", start=d(2), **g)]
        with tempfile.TemporaryDirectory() as td:
            res, mail = self.run_check(td, items=items)
            first = self.slides(res)[0][1]
        box = mail.split("내일 공고 예고")[1].split("</div>")[0]
        self.assertIn('color:#B91C1C"><b>[마감] 내일마감 (경기 평택시 고덕동)', box)
        self.assertIn('color:#0B4F9C"><b>[접수 시작] 내일시작', box)
        self.assertNotIn("모레시작", box)
        for t in ("내일 마감 1건 신청 여부 결정: 내일마감", "내일 접수 시작 1건 공고문 확인: 내일시작", "송파구 공고 0건", "[마감] 내일마감"):
            self.assertIn(t, first)

    def test_extra_analysis_in_mail_and_pptx(self):
        from pptx import Presentation
        report = load_report()
        x = {"formulas": "2번 × 4번", "market": [["서울", "-0.1%"]], "market_src": "보도", "market_url": "https://e.com", "sources": [["청약홈", "https://e.com/a"]], "todo": [["12.28", "접수", "접수증 저장"]], "rr": [["선택", "보상", "위험", "R:R", "그만둘 조건", "판단"], [["청약", "8", "4", "2.0", "자격 없음", "한다"]]], "rechecked": ["거래 1건 대조"],
             "picks": [{"name": "공고0", "tag": "시세차익", "basis": "11월 실거래", "compare": [["단지", "가격"], [["가나", "1억"], ["비교1", "2억"], ["비교2", "3억"]]], "cost": "비용", "merits": "장점", "cons": "주의", "qualify": "일정"}],
             "analysis": [{"title": f"분석{i}", "table": [["가", "나"], [["1", "2"]]], "paras": ["반대 시나리오" + "가" * 320]} for i in range(5)],
             "ideas": [["전세", f"아이디어{i}", "나" * 100, "다" * 100, "라" * 100] for i in range(10)]}
        with tempfile.TemporaryDirectory() as td:
            f = Path(td) / "x.json"
            f.write_text(json.dumps(x, ensure_ascii=False), encoding="utf-8")
            res, mail = self.run_check(td, items=[self.notice(name=f"공고{i}") for i in range(8)], extra=f)
            sl = [s.shapes.title.text_frame.text for s in Presentation(res["attachments"][0]).slides]
            links = [r.hyperlink.address for sh in Presentation(res["attachments"][0]).slides[-1].shapes if sh.has_table for c in sh.table.iter_cells() for p in c.text_frame.paragraphs for r in p.runs]
            script = Path(res["attachments"][1]).read_text(encoding="utf-8")
            f.write_text(json.dumps({**x, "ideas": x["ideas"][:9]}, ensure_ascii=False), encoding="utf-8")
            with self.assertRaises(SystemExit):
                report.load_extra(f)
        for t in (report.GENIUS, "분석4", report.IDEAS + " 10가지", "10. [전세] 아이디어9"):
            self.assertIn(t, mail)
        self.assertIn("분석4", sl)
        self.assertIn("[시세차익] 공고0", sl)
        self.assertIn("[시세차익] 공고0", mail)
        self.assertEqual(sl[-3:], [report.IDEAS + " 9~10 / 10", "실전 카드: 날짜별 할 일", "Sources: 인용한 원문"])
        self.assertIn("https://e.com/a", links)
        for t in ("이전 텍스트를 모두 대신합니다", "[1-1]", f"- {len(sl)}쪽: Sources", "[ ] 12.28: 접수 (완료 기준: 접수증 저장)", "[9-1]", "[9-2] 다시 확인한 것\n- 거래 1건 대조", "[11]", "[3] 쪽별", f"- {len(sl)}쪽 Sources", "[4]", "[5] 쌍둥이 비교표\n[해당 없음", "[6]", "- 청약 | 8 | 4 | 2.0", "없음 (도형"):
            self.assertIn(t, script)

    def test_countdown_counts_weekdays_before_the_date(self):
        r, d = load_report(), datetime(2026, 12, 26).date()
        out = r.countdown([dict(name="나", start="2027-01-04", end="2027-01-07"), dict(name="가", start="2026-12-28", end="2026-12-28"), dict(name="다", start="", end="2026-12-30")], d)
        self.assertEqual([v[:4] for _, v, _ in out], [["가", "12.28 접수 시작", "D-2", "0일"], ["다", "12.30 마감", "D-4", "2일"], ["나", "01.04 접수 시작", "D-9", "4일"]])

    def test_old_mark_and_dday(self):
        r, d = load_report(), datetime(2026, 12, 25).date()
        self.assertEqual([r.old_mark(x, d) for x in ("2026-12-24", "2026-12-23", "2025-09-09")], ["", " [구버전 · 12/23]", " [구버전 · 25/09/09]"])
        self.assertEqual([r.dday(dict(start=a, end=b), d) for a, b in (("2026-12-28", "2026-12-30"), ("2026-12-21", "2027-01-05"), ("", "2026-12-25"))], ["접수 D-3", "마감 D-11", "오늘 마감"])

    def test_tomorrow_box_empty(self):
        with tempfile.TemporaryDirectory() as td:
            _, mail = self.run_check(td)
        self.assertIn("내일 접수를 시작하거나 마감하는 서울·경기 공고 없음", mail)

    def test_new_deal_shows_table_in_summary(self):
        with tempfile.TemporaryDirectory() as td:
            res, mail = self.run_check(td, sent=[])
            sl = next(x for x in self.slides(res) if "새로 신고된" in x[0])
        self.assertEqual((sl[0], sl[2]), ("송파성원상떼빌, 새로 신고된 거래 1건", 1))
        self.assertIn("신규 신고 거래 1건", mail)

    def test_new_and_soon_notices(self):
        today = datetime.now(KST).date().isoformat()
        with tempfile.TemporaryDirectory() as td:
            res, mail = self.run_check(td, sent=[], items=[self.notice(), self.notice(name="마감 단지", end=today, mailed="2026-12-02")])
        self.assertEqual(res["status"], "new")
        self.assertEqual(res["top"], ["송파성원상떼빌 신규 거래 1건", "신규 서울·경기 청약 공고 1건", "오늘·내일 접수 마감 서울·경기 청약 1건"])
        self.assertIn('color:#B91C1C">[마감임박] 마감 단지', mail)
        self.assertNotIn("변동 없음", mail.split("진행 중인")[0])

    def test_unchecked_data_is_not_called_unchanged(self):
        with tempfile.TemporaryDirectory() as td:
            res, mail = self.run_check(td, days=1, checked="2020-01-01")
            self.assertEqual((res["status"], len(res["attachments"])), ("stale", 2))
        self.assertIn("갱신 지연", res["top"][0])
        self.assertIn("확인 지연", res["top"][1])
        self.assertNotIn("변동 없음", mail)
        self.assertIn("거래·청약은 오늘 자료로 확인하지 못함", mail)

    def test_not_ready_makes_mail_without_pptx(self):
        with tempfile.TemporaryDirectory() as td:
            res, mail = self.run_check(td, rows=[], items=[self.notice()])
            self.assertFalse((Path(td) / "o" / "pending.json").exists())
        self.assertEqual((res["status"], res["attachments"]), ("not_ready", []))
        self.assertIn("확인하지 못했습니다", mail)
        self.assertIn("가나 아파트", mail)


if __name__ == "__main__":
    unittest.main()
