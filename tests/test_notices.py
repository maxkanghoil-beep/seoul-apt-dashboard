"""청약 공고 목록 갱신 테스트. 실행: python3 -m unittest discover -s tests"""
import importlib.util, json, tempfile, unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("notices", ROOT / ".claude" / "skills" / "apt-new-deals" / "notices.py")
notices = importlib.util.module_from_spec(spec)
spec.loader.exec_module(notices)
A = {"name": "가", "type": "민영", "posted": "2026-12-20", "start": "2026-12-24", "end": "2026-12-25", "when": "12.24~25", "src": "청약홈 원문", "url": "https://a.kr/"}


class NoticesTest(unittest.TestCase):
    def test_merge_updates_adds_drops_and_keeps_mailed(self):
        data = {"checked": "2026-12-23", "items": [{**A, "mailed": "2026-12-23"}, {**A, "name": "끝", "end": "2026-12-23"}, {**A, "name": "유지"}]}
        out = notices.merge(data, [{**A, "when": "정정"}, {**A, "name": "나"}], "2026-12-24")
        self.assertEqual([i["name"] for i in out["items"]], ["가", "유지", "나"])
        self.assertEqual((out["items"][0]["when"], out["items"][0]["mailed"], out["checked"]), ("정정", "2026-12-23", "2026-12-24"))
        s = notices.summary(out, "2026-12-24")
        self.assertEqual((s["new"], s["soon"]), (["유지", "나"], ["가", "유지", "나"]))

    def test_reference_items_not_counted_as_housing(self):
        s = notices.summary({"checked": "2026-12-24", "items": [notices.check(A), notices.check({**A, "name": "오피", "kind": "참고"})]}, "2026-12-24")
        self.assertEqual((s["count"], s["new"], s["soon"], s["refs"]), (1, ["가"], ["가"], ["오피"]))

    def test_bad_items_rejected(self):
        for bad in ({"end": ""}, {"end": "12.25"}, {"start": "2026-12-26"}, {"url": "javascript:1"}, {"xx": "1"}, {"kind": "기타"}):
            with self.assertRaises(ValueError):
                notices.check({**A, **bad})

    def test_page_roundtrip_changes_only_slot(self):
        src = (ROOT / "부동산.html").read_bytes().decode("utf-8")
        with tempfile.TemporaryDirectory() as td:
            page, f = Path(td) / "p.html", Path(td) / "i.json"
            page.write_bytes(src.encode("utf-8"))
            f.write_text(json.dumps([{**A, "name": "</script><b>", "end": "2099-01-01"}]), encoding="utf-8")
            with mock.patch.object(notices, "PAGE", page), mock.patch("builtins.print"):
                notices.main(["apply", str(f)])
                notices.main(["mark"])
            out = page.read_bytes().decode("utf-8")
        self.assertEqual(notices.SLOT.sub("", src), notices.SLOT.sub("", out))
        items = json.loads(notices.SLOT.search(out)[2])["items"]
        self.assertEqual(items[-1]["name"], "</script><b>")
        self.assertTrue(all(i["mailed"] for i in items))


if __name__ == "__main__":
    unittest.main()
