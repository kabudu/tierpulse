"""Opt-in publisher. Run in the credential owner's environment, never the API."""

import json
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import build_opener, HTTPRedirectHandler, Request
from urllib.error import HTTPError
import xml.etree.ElementTree as ET


class FixedOrigin(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def fetch(url, headers, params=None, xml=False):
    if params:
        url += "?" + urlencode(params)
    with build_opener(FixedOrigin).open(Request(url, headers=headers), timeout=8) as r:
        body = r.read(8_000_001)
    if len(body) > 8_000_000:
        raise ValueError("feed too large")
    return body if xml else json.loads(body)


def epoch(value):
    d = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if not d.tzinfo:
        raise ValueError("timestamp lacks timezone")
    return int(d.timestamp())


def articles(source, since):
    alpaca = source == "alpaca"
    start = datetime.fromtimestamp(since, timezone.utc).isoformat()
    if alpaca:
        url = "https://data.alpaca.markets/v1beta1/news"
        headers = {
            "APCA-API-KEY-ID": os.environ["ALPACA_LIVE_API_KEY_ID"],
            "APCA-API-SECRET-KEY": os.environ["ALPACA_LIVE_API_SECRET_KEY"],
        }
        params = {
            "start": start,
            "limit": 50,
            "include_content": "false",
            "sort": "desc",
        }
    else:
        url = "https://api.massive.com/v2/reference/news"
        headers = {"Authorization": "Bearer " + os.environ["MASSIVE_API_KEY"]}
        params = {
            "published_utc.gte": start,
            "limit": 1000,
            "order": "desc",
            "sort": "published_utc",
        }
    rows = []
    for _ in range(16 if alpaca else 3):
        data = fetch(url, headers, params)
        for item in data["news" if alpaca else "results"]:
            rows.append(
                dict(
                    source=source,
                    ts=epoch(item["created_at" if alpaca else "published_utc"]),
                    title=item["headline" if alpaca else "title"][:450],
                    symbols=item.get("symbols" if alpaca else "tickers") or [],
                )
            )
        if alpaca and data.get("next_page_token"):
            params["page_token"] = data["next_page_token"]
        elif not alpaca and data.get("next_url"):
            from urllib.parse import parse_qs, urlsplit

            params = {"cursor": parse_qs(urlsplit(data["next_url"]).query)["cursor"][0]}
        else:
            return rows
        time.sleep(0.5)
    raise ValueError("incomplete pagination")


def filings(body, tickers):
    if b"<!DOCTYPE" in body.upper() or b"<!ENTITY" in body.upper():
        raise ValueError("unsafe feed")
    root = ET.fromstring(body)
    if not root.tag.endswith("feed"):
        raise ValueError("not an Atom feed")
    for entry in root.findall("{*}entry"):
        title = entry.findtext("{*}title", "")
        form = title.split(" - ")[0].strip()
        match = re.search(r"\((\d{7,10})\)", title)
        if (
            form not in {"8-K", "10-Q", "10-K", "4", "S-3", "SC 13D", "SCHEDULE 13D"}
            or not match
        ):
            continue
        cik = str(int(match[1]))
        if cik in tickers and "(Reporting)" not in title:
            yield dict(
                source="sec",
                ts=epoch(entry.findtext("{*}updated")),
                title=form,
                accession=entry.findtext("{*}id", "")[-100:],
                symbols=tickers[cik],
            )


def sec_events(root, now):
    headers = {"User-Agent": "TierPulse research " + os.environ["TP_SEC_CONTACT"]}
    cache = root / "ciks.json"
    if not cache.exists() or now - cache.stat().st_mtime > 86400:
        items = fetch("https://www.sec.gov/files/company_tickers.json", headers)
        tickers = {}
        for item in items.values():
            tickers.setdefault(str(item["cik_str"]), []).append(item["ticker"])
        write(cache, tickers)
        time.sleep(1)
    body = fetch(
        "https://www.sec.gov/cgi-bin/browse-edgar",
        headers,
        dict(action="getcurrent", owner="include", count=100, output="atom"),
        xml=True,
    )
    return list(filings(body, json.loads(cache.read_text())))


def write(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, separators=(",", ":")))
    tmp.replace(path)


def collect(root, now):
    path = root / "feeds.json"
    state = json.loads(path.read_text()) if path.exists() else {}
    for source, key, interval in [
        ("alpaca", "ALPACA_LIVE_API_KEY_ID", 600),
        ("massive", "MASSIVE_API_KEY", 1800),
        ("sec", "TP_SEC_CONTACT", 300),
    ]:
        if not os.getenv(key):
            state.pop(source, None)
            continue
        prev = state.get(source, {})
        if prev.get("next", 0) > now:
            continue
        try:
            since = max(now - 86400, prev.get("updated", 0) - 600)
            fresh = (
                sec_events(root, now) if source == "sec" else articles(source, since)
            )
            rows = {}
            for row in prev.get("rows", []) + fresh:
                if now - 86400 <= row["ts"] <= now and row["symbols"]:
                    rows[row.get("accession") or (row["title"], row["ts"])] = row
            prev = dict(
                updated=now,
                rows=sorted(rows.values(), key=lambda r: -r["ts"])[:4000],
                status="ok",
                next=now + interval,
            )
        except Exception as exc:
            failures = min(5, prev.get("failures", 0) + 1)
            reason = "PROVIDER_UNAVAILABLE"
            if isinstance(exc, HTTPError) and exc.code == 429:
                reason = "PROVIDER_RATE_LIMITED"
            elif isinstance(getattr(exc, "reason", exc), TimeoutError):
                reason = "PROVIDER_TIMEOUT"
            prev.update(
                failures=failures,
                next=now + min(3600, 300 * 2 ** (failures - 1)),
                status=reason,
            )
        state[source] = prev
        print(source, prev["status"], len(prev.get("rows", [])), flush=True)
        write(path, state)
    write(path, state)


if __name__ == "__main__":
    collect(Path(os.environ["TP_FEED_DIR"]), int(time.time()))
