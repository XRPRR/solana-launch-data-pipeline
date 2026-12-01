# Solana Token-Launch Data Pipeline (fraud-detection research)

A **read-only** Python pipeline that collects on-chain data about new tokens launched on Pump.fun
(Solana) and studies how scam launches work: coordinated wallets, insider selling, and what happens
to a token 24 hours after launch.

> Research project, work in progress. **Read-only by design:** the code never signs or sends a
> transaction, never connects to a wallet, and blocks any RPC method that would send one.
> Code and comments are in French.

## Why

Most tokens launched on Pump.fun are abandoned or "rug-pulled" within hours. This project builds a
clean, reproducible dataset to measure that honestly, and to test whether scam launches can be
detected from data available at the time of launch.

## What it does

- **Collection.** Lists every token creation through the Pump.fun mint authority, then fetches each
  token's trades (bonding curve and PumpSwap pool) for its first 60 minutes, using the Helius API and
  DexScreener.
- **Cost control.** Credit counter with a daily cap, rate-limit handling with retries, and a local
  cache of every raw API response (compressed JSON in SQLite), so past data is never paid for twice.
- **Wallet analysis.** Traces how early buyers were funded and groups them into clusters. A
  "synchronised funding" rule (wallets funded within 2 seconds of each other before launch) detects
  coordinated groups.
- **Validation.** A placebo test checks the rule is not chance: 59 wallet pairs funded 0–2 s apart
  versus 0 pairs at 30–32 s.
- **Labels.** Stores raw values at launch and at t+24 h, and computes three competing definitions of
  a "dead" token so the final label can be chosen on evidence.
- **Completeness checks.** An independent scan of the Pump.fun program found 0 missing creations over
  a 10-minute window.

## First results (prototype, 20 random tokens)

| Measure | Value |
|---|---|
| New tokens per day | about 38,000 |
| Tokens with a coordinated-wallet cluster | 7 of 20 |
| Median API cost per token | 84 credits |

The sample is far too small for conclusions; the next step is a larger sample, then a
machine-learning classifier (scikit-learn / LightGBM) using only features available at decision time.

## Tech stack

Python 3.11 · `uv` · `requests` · SQLite · Helius RPC and decoded-events API · DexScreener API

## Run it

```powershell
uv sync
copy .env.example .env    # then paste your own Helius API key
uv run python test_connexion.py
uv run python prototype.py
```

The `.env` file and the `data/` folder are ignored by git.

## Main files

| File | Role |
|---|---|
| `helius.py` | Read-only API client: credit cap, cache, retries, blocked write methods |
| `pumpfun.py`, `transactions.py` | Decoding of Pump.fun creation and trade events |
| `echantillon.py`, `verif_completude.py` | Random sampling and completeness check |
| `financement.py`, `clusters.py`, `historique.py` | Wallet funding, clustering, wallet history |
| `chronologie.py`, `mesures.py`, `labels.py` | Timeline, raw measures, label definitions |
| `stockage.py`, `rapport.py`, `prototype.py` | SQLite storage, report, end-to-end run |
