"""Synthetic support tickets for the post "Why Boosted Trees Are Still the Baseline to Beat on Tabular Data".

Writes tickets.csv: 200,000 tickets opened between 2026-03-01 and 2026-11-01 (UTC).
- Breach risk rises with queue depth three times faster for email than for chat, phone, and web.
- About 10% of response_median_7d values are left empty at random.
- From October, about 5% of tickets come from a new channel, "whatsapp", with the same breach rule as chat.

Run: python make_tickets.py
"""
import numpy as np
import pandas as pd

rng = np.random.default_rng(0)
n = 200_000
start = pd.Timestamp("2026-03-01", tz="UTC")
end = pd.Timestamp("2026-11-01", tz="UTC")
opened = start + pd.to_timedelta(rng.uniform(0, (end - start).total_seconds(), n), unit="s")
opened = pd.Series(opened).sort_values().reset_index(drop=True)

channel = rng.choice(["email", "chat", "phone", "web"], size=n, p=[0.45, 0.3, 0.1, 0.15]).astype(object)
late = (opened >= pd.Timestamp("2026-10-01", tz="UTC")).to_numpy() & (rng.uniform(size=n) < 0.05)
channel[late] = "whatsapp"

queue_depth = rng.poisson(15, n)
account_age_days = rng.exponential(400, n).round()
response_median_7d = rng.gamma(4, 60, n).round(1)
response_median_7d[rng.uniform(size=n) < 0.10] = np.nan

slope = np.where(channel == "email", 0.12, 0.04)
logit = -4.0 + slope * queue_depth - 0.0008 * account_age_days + np.nan_to_num(0.004 * response_median_7d, nan=0.9)
p = 1 / (1 + np.exp(-logit))
breached = (rng.uniform(size=n) < p).astype(int)

pd.DataFrame({
    "opened_at": opened.dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
    "queue_depth": queue_depth,
    "account_age_days": account_age_days,
    "response_median_7d": response_median_7d,
    "channel": channel,
    "breached_24h": breached,
}).to_csv("tickets.csv", index=False)
print("rows", n, "breach rate", breached.mean().round(3))
