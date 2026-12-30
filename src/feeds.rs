use crate::models::Symbol;
use chrono::Utc;
use serde::Deserialize;
use serde_json::{Value, json};
use std::{
    collections::{HashMap, HashSet},
    sync::{Arc, LazyLock},
    time::Duration,
};

#[derive(Deserialize)]
struct Feed {
    #[serde(default)]
    updated: i64,
    status: String,
    #[serde(default)]
    rows: Vec<Row>,
}
#[derive(Deserialize)]
struct Row {
    ts: i64,
    title: String,
    symbols: Vec<String>,
    accession: Option<String>,
}
type Feeds = HashMap<String, Feed>;
static CACHE: LazyLock<moka::future::Cache<String, Arc<Feeds>>> = LazyLock::new(|| {
    moka::future::Cache::builder()
        .max_capacity(1)
        .time_to_live(Duration::from_secs(30))
        .build()
});

#[derive(Default)]
pub struct Context {
    pub enabled: bool,
    pub titles: HashMap<String, Vec<String>>,
    pub events: Vec<Value>,
    pub health: HashMap<String, String>,
}
impl Context {
    pub async fn load(symbols: &[Symbol], hours: i32, limit: i32) -> Self {
        let Ok(path) = std::env::var("TP_FEED_FILE") else {
            return Self::default();
        };
        let feeds = CACHE
            .get_with(path.clone(), async move {
                tokio::task::spawn_blocking(move || {
                    use std::io::Read;
                    let data = std::fs::File::open(path).ok().and_then(|file| {
                        serde_json::from_reader::<_, Feeds>(file.take(16_000_000)).ok()
                    });
                    Arc::new(data.unwrap_or_default())
                })
                .await
                .unwrap_or_default()
            })
            .await;
        Self::select(&feeds, symbols, hours, limit, Utc::now().timestamp())
    }
    fn select(feeds: &Feeds, symbols: &[Symbol], hours: i32, limit: i32, now: i64) -> Self {
        let mut out = Self {
            enabled: true,
            ..Self::default()
        };
        let requested: HashSet<_> = symbols.iter().map(|s| s.ticker.as_str()).collect();
        let mut matched = vec![];
        if feeds.is_empty() {
            out.health
                .insert("snapshot".into(), "PROVIDER_UNAVAILABLE".into());
        }
        for (name, feed) in feeds {
            let fresh =
                (0..=if name == "massive" { 3900 } else { 1500 }).contains(&(now - feed.updated));
            let status = if !fresh && feed.status == "ok" {
                "STALE_SENTIMENT"
            } else {
                &feed.status
            };
            out.health.insert(name.clone(), status.into());
            if !fresh {
                continue;
            }
            for row in &feed.rows {
                if row.title.trim().is_empty()
                    || !(0..=i64::from(hours) * 3600).contains(&(now - row.ts))
                {
                    continue;
                }
                for ticker in &row.symbols {
                    if !requested.contains(ticker.as_str()) {
                        continue;
                    }
                    if name == "sec" && out.events.len() < 100 {
                        out.events.push(json!({"symbol":ticker,"form":row.title,"accession":row.accession,"timestamp":row.ts}));
                    } else if matches!(name.as_str(), "alpaca" | "massive") {
                        matched.push((std::cmp::Reverse(row.ts), ticker, &row.title));
                    }
                }
            }
        }
        matched.sort_unstable();
        for (_, symbol, title) in matched {
            let titles = out.titles.entry(symbol.clone()).or_default();
            if titles.len() < limit as usize
                && !titles
                    .iter()
                    .any(|x| x.trim().eq_ignore_ascii_case(title.trim()))
            {
                titles.push(title.clone());
            }
        }
        out
    }
    pub fn absence(&self) -> &'static str {
        for status in [
            "PROVIDER_RATE_LIMITED",
            "PROVIDER_TIMEOUT",
            "PROVIDER_UNAVAILABLE",
            "STALE_SENTIMENT",
        ] {
            if self.health.iter().any(|(k, v)| k != "sec" && v == status) {
                return status;
            }
        }
        if self.health.contains_key("alpaca") || self.health.contains_key("massive") {
            "NO_RECENT_NEWS"
        } else {
            "PROVIDER_UNAVAILABLE"
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn dated_and_deduplicated() {
        let mut feeds:Feeds=serde_json::from_value(json!({
          "alpaca":{"updated":5000,"status":"ok","rows":[{"ts":4900,"title":"Today","symbols":["A"]},{"ts":5100,"title":"Future","symbols":["A"]}]},
          "massive":{"updated":5000,"status":"ok","rows":[{"ts":4899,"title":"today","symbols":["A"]},{"ts":10,"title":"Old","symbols":["A"]}]},
          "sec":{"updated":5000,"status":"ok","rows":[{"ts":4999,"title":"8-K","symbols":["A"]}]}
        })).unwrap();
        let symbols = [Symbol {
            ticker: "A".into(),
            name: "A".into(),
        }];
        let c = Context::select(&feeds, &symbols, 1, 10, 5000);
        assert_eq!(c.titles["A"], ["Today"]);
        assert_eq!(c.events.len(), 1);
        assert_eq!(c.absence(), "NO_RECENT_NEWS");
        feeds.get_mut("alpaca").unwrap().status = "PROVIDER_TIMEOUT".into();
        assert_eq!(
            Context::select(&feeds, &symbols, 1, 10, 5000).absence(),
            "PROVIDER_TIMEOUT"
        );
        assert!(
            Context::select(&feeds, &symbols, 24, 10, 10000)
                .titles
                .is_empty()
        );
    }
}
