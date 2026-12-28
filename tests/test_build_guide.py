import datetime as dt
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import build_guide as guide


class FeedTests(unittest.TestCase):
    def test_invalid_xml_is_retried_without_trimming(self):
        bad = b"<tv></tv><extra/>"
        with patch.object(guide, "fetch", return_value=bad) as fetch, patch.object(guide.time, "sleep"):
            with self.assertRaises(ET.ParseError):
                guide.fetch_xmltv("primary")
            self.assertEqual(fetch.call_count, 3)

    def test_transient_bad_feed_recovers(self):
        with patch.object(guide, "fetch", side_effect=[b"<tv/>junk", b"<tv/>"]), patch.object(guide.time, "sleep"):
            self.assertEqual(guide.fetch_xmltv("primary").tag, "tv")

    def test_html_is_rejected(self):
        with patch.object(guide, "fetch", return_value=b"<html/>"), patch.object(guide.time, "sleep"):
            with self.assertRaises(ValueError):
                guide.fetch_xmltv("primary")

    def run_build(self, primary, secondary, previous):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        out = root / "guide.json"
        out.write_text(json.dumps(previous), encoding="utf-8")
        config = root / "channels.json"
        config.write_text(json.dumps({"groups": {"movies": ["Viasat Kino HD", "Other"]}, "aliases": {}}))
        def load(url, **kwargs):
            value = primary if url == guide.EPG_URL else secondary
            if isinstance(value, Exception):
                raise value
            return ET.fromstring(value)
        patches = [patch.object(guide, "OUT", out), patch.object(guide, "CONFIG", config),
                   patch.object(guide, "fetch_xmltv", side_effect=load), patch.object(guide, "enrich"),
                   patch.dict(guide.os.environ, {"ENABLE_TELEPROGRAMA": "0"})]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        return out

    def feed(self, channel="tv1000-cee", title="Fresh"):
        day = dt.datetime.now(guide.KYIV).strftime("%Y%m%d")
        return f'<tv><channel id="{channel}"><display-name>Viasat Kino HD</display-name></channel><programme channel="{channel}" start="{day}120000 +0200"><title>{title}</title></programme></tv>'

    def test_primary_failure_uses_secondary_and_preserves_other_cached_channels(self):
        today = dt.datetime.now(guide.KYIV).date().isoformat()
        old = {"days": [{"date": today, "programmes": [
            {"channel": "Other", "start_time": "10:00", "title": "Cached"},
            {"channel": "Viasat Kino HD", "start_time": "10:00", "title": "Obsolete"}]}]}
        out = self.run_build(ET.ParseError("junk after document element"), self.feed(), old)
        guide.main()
        result = json.loads(out.read_text(encoding="utf-8"))
        titles = [p["title"] for d in result["days"] for p in d["programmes"]]
        self.assertEqual(set(titles), {"Fresh", "Cached"})
        self.assertEqual(result["cached_programmes"], 1)
        self.assertIn("ParseError", result["primary_source_error"])

    def test_total_failure_keeps_file_byte_for_byte(self):
        out = self.run_build(ET.ParseError("bad primary"), ET.ParseError("bad secondary"), {"days": []})
        original = out.read_bytes()
        with self.assertRaisesRegex(RuntimeError, "No fresh programmes"):
            guide.main()
        self.assertEqual(out.read_bytes(), original)

    def test_primary_wins_duplicate_slot(self):
        out = self.run_build(self.feed(title="Primary"), self.feed(title="Secondary"), {"days": []})
        guide.main()
        result = json.loads(out.read_text(encoding="utf-8"))
        titles = [p["title"] for d in result["days"] for p in d["programmes"]]
        self.assertEqual(titles, ["Primary"])
        self.assertIsNone(result["primary_source_error"])

    def test_secondary_failure_does_not_block_valid_primary(self):
        out = self.run_build(self.feed(), OSError("secondary offline"), {"days": []})
        guide.main()
        self.assertIsNone(json.loads(out.read_text(encoding="utf-8"))["primary_source_error"])

    def test_valid_but_empty_sources_do_not_overwrite_cached_today(self):
        today = dt.datetime.now(guide.KYIV).date().isoformat()
        old = {"days": [{"date": today, "programmes": [{"channel": "Other", "title": "Old"}]}]}
        out = self.run_build(ET.ParseError("bad primary"), "<tv/>", old)
        original = out.read_bytes()
        with self.assertRaisesRegex(RuntimeError, "No fresh programmes"):
            guide.main()
        self.assertEqual(out.read_bytes(), original)


if __name__ == "__main__":
    unittest.main()

