# Shared feeds (optional)

- [x] Isolate collection, limit pagination, deduplicate titles and back off per source.
- [x] Score recent tagged headlines locally before existing providers. Never score filings as headlines.
- [x] Expose filing metadata, provider_health and news_status; no ticker-only LLM in snapshot mode.

Run scripts/collect_feeds.py (Python 3.11+, also shipped at /opt/tierpulse/collect_feeds.py)
every five minutes under the credential owner with TP_FEED_DIR set to a
private writable directory. Set only the desired sources: ALPACA_LIVE_API_KEY_ID
and ALPACA_LIVE_API_SECRET_KEY for data.alpaca.markets news, MASSIVE_API_KEY for
api.massive.com ticker news, TP_SEC_CONTACT for www.sec.gov Atom and company
tickers. Use a real contact address. No redirects. SEC is a sample of the latest
100 filings per poll, not a complete filing history. Only mapped issuer events
are included. Keep the results private and follow provider terms.

Mount that directory read-only in TierPulse, setting TP_FEED_FILE to the
absolute path of feeds.json. Never pass the publisher keys to the API.
The API caches snapshots for 30 seconds. Snapshot lookback is at most 24h.
NO_RECENT_NEWS means no usable match in observed coverage, not a guarantee
that no story exists. A cooldown is provider-wide; see provider_health.
Unavailable results must not be used as neutral trading inputs.
Remove TP_FEED_FILE to restore legacy mode. Test with python3 -B scripts/test_collect_feeds.py.
