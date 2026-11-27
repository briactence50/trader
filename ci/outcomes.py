#!/usr/bin/env python3
"""Après la clôture : ajoute au journal l'issue de chaque signal (TP, SL ou clôture).

Règles prudentes : si le SL et le TP sont touchés dans la même bougie de 5 min, le SL compte
en premier ; un gap au-delà du SL est exécuté à l'ouverture. Sortie forcée à 15 h 55 (New York).
Les signaux rejetés par le filtre sont aussi évalués : c'est ce qui permet de savoir si le filtre aide.
"""
import datetime
import json
import os
import sys
import urllib.request
from zoneinfo import ZoneInfo

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NY = ZoneInfo("America/New_York")
FLAT_BY = (15, 55)


def fetch_bars(symbol):
    url = "https://query2.finance.yahoo.com/v8/finance/chart/%s?range=1d&interval=5m" % symbol
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        res = json.load(r)["chart"]["result"][0]
    q = res["indicators"]["quote"][0]
    bars = []
    for i, ts in enumerate(res["timestamp"]):
        o, h, l, c = q["open"][i], q["high"][i], q["low"][i], q["close"][i]
        if None in (o, h, l, c):
            continue
        t = datetime.datetime.fromtimestamp(ts, NY)
        bars.append({"t": t.hour * 60 + t.minute, "o": o, "h": h, "l": l, "c": c})
    return bars


def to_min(s):
    t = datetime.datetime.strptime(s.strip(), "%I:%M %p")
    return t.hour * 60 + t.minute


def outcome(rec, bars):
    """Retourne {"outcome","exit","R"} pour un signal qui a un plan, ou None si les données manquent."""
    entry, stop, target, risk = rec["entry"], rec["stop"], rec["target"], rec["risk"]
    start = to_min(rec["entry_time"])
    flat = FLAT_BY[0] * 60 + FLAT_BY[1]
    last = None
    for b in bars:
        if b["t"] < start:
            continue
        if b["t"] >= flat:
            return _res("close", b["o"], entry, risk)
        last = b
        if b["o"] <= stop:
            return _res("stop", b["o"], entry, risk)
        if b["l"] <= stop:
            return _res("stop", stop, entry, risk)
        if b["o"] >= target:
            return _res("target", b["o"], entry, risk)
        if b["h"] >= target:
            return _res("target", target, entry, risk)
    if last is None:
        return None
    return _res("close", last["c"], entry, risk)


def _res(kind, price, entry, risk):
    return {"outcome": kind, "exit": round(price, 2), "R": round((price - entry) / risk, 2)}


def main():
    day = datetime.datetime.now(NY).strftime("%Y-%m-%d")
    path = os.environ.get("JOURNAL_FILE") or os.path.join(ROOT, "journal", "%s.json" % day)
    try:
        with open(path) as f:
            records = json.load(f)
    except (OSError, ValueError):
        print("pas de journal aujourd'hui")
        return 0
    done = 0
    for rec in records:
        if "entry" not in rec or "outcome" in rec:
            continue
        try:
            res = outcome(rec, fetch_bars(rec["symbol"]))
        except Exception:
            res = None
        if res is None:
            rec["outcome"] = "no_data"
            continue
        rec.update(res)
        if rec.get("sent"):
            rec["pnl_eur"] = round(rec["units"] * (res["exit"] - rec["entry"]) / rec["rate"], 2)
        done += 1
    with open(path, "w") as f:
        json.dump(records, f, ensure_ascii=False, indent=1)
    print("%d issues enregistrees" % done)
    return 0


if __name__ == "__main__":
    sys.exit(main())
