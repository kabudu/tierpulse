import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

import collect_feeds as f


class FeedTest(unittest.TestCase):
    @patch.dict(
        f.os.environ,
        {"ALPACA_LIVE_API_KEY_ID": "test", "ALPACA_LIVE_API_SECRET_KEY": "test"},
        clear=True,
    )
    def test_merge_cooldown(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            item = {
                "headline": "hi",
                "created_at": "2026-12-30T14:00:00Z",
                "symbols": ["A"],
            }
            now = f.epoch(item["created_at"])
            with patch.object(
                f,
                "fetch",
                side_effect=[
                    {"news": [item], "next_page_token": "next"},
                    {"news": [item]},
                    HTTPError("", 429, "", {}, None),
                ],
            ) as fetch:
                f.collect(root, now)
                f.collect(root, now + 600)
                f.collect(root, now + 601)
                self.assertEqual(fetch.call_count, 3)
                state = f.json.loads((root / "feeds.json").read_text())["alpaca"]
                self.assertEqual(len(state["rows"]), 1)
                self.assertEqual(state["status"], "PROVIDER_RATE_LIMITED")

    def test_sec(self):
        feed = b'<feed xmlns="urn:atom"><entry><title>8-K - Corp (0000123) (Filer)</title><updated>2026-12-29T10:00:00Z</updated><id>filing</id></entry></feed>'
        rows = list(f.filings(feed, {"123": ["CORP"]}))
        self.assertEqual(rows[0]["title"], "8-K")
        self.assertEqual(rows[0]["symbols"], ["CORP"])
        self.assertEqual(list(f.filings(feed, {})), [])
        with self.assertRaises(ValueError):
            list(f.filings(b"<!DOCTYPE foo><feed/>", {}))


if __name__ == "__main__":
    unittest.main()
