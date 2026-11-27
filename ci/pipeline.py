#!/usr/bin/env python3
"""Pipeline CFD : scan -> entrée -> plan TP/SL -> simulation -> taille -> notification ntfy.

Réutilise les scripts trader-* (day-trader-fr, licence MIT) sans les modifier.
Ne passe AUCUN ordre : il envoie seulement un ticket en notification.

    python3 ci/pipeline.py            # un passage
    python3 ci/pipeline.py --ping     # envoie une notification de test

Variables d'environnement : NTFY_TOPIC (secret), EURUSD, TRADER_NOW,
NTFY_DRY, OFFLINE_SCAN / OFFLINE_ENTRY / OFFLINE_TM (tests hors ligne).
Les journaux n'affichent ni ticker ni montant : le dépôt est public.
"""
import datetime
import json
import math
import os
import subprocess
import sys
import urllib.request
from zoneinfo import ZoneInfo

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATE_DIR = os.environ.get("STATE_DIR", os.path.join(ROOT, ".state"))
NY, PARIS = ZoneInfo("America/New_York"), ZoneInfo("Europe/Paris")

CFG = {
    "max_exposure_eur": 100.0,     # exposition maximale par trade (nombre d'unités x prix)
    "max_loss_eur": 20.0,          # perte maximale au stop par trade
    "max_trades_per_day": 3,
    "max_daily_loss_eur": 60.0,    # somme des pertes au stop des tickets du jour
    "unit_step": 0.01,             # volume minimum XTB annoncé : 0,01 lot (à vérifier)
    "min_price": 5.0,
    "no_entries_before": (9, 50),  # heure de New York
    "no_entries_after": (15, 30),
    "flat_by": (15, 55),
    "max_eval_per_run": 8,
    "max_trigger_age_min": 15,
    "targets": ["1R", "2R"],
    "min_mc_avg_r": 0.05,
    "min_hist_trades": 15,
}


def log(msg):
    print(msg, flush=True)


def run(script, args, cwd, offline=None):
    cmd = [sys.executable, "-I", os.path.join(ROOT, script)] + args
    if offline:
        cmd += ["--offline", offline]
    if os.environ.get("TRADER_NOW") and "--now" not in args:
        cmd += ["--now", os.environ["TRADER_NOW"]]
    p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=240)
    return p.returncode, p.stdout, p.stderr


def parse_json(text):
    try:
        return json.loads(text)
    except ValueError:
        return None


def load_state(day):
    path = os.path.join(STATE_DIR, "state.json")
    try:
        with open(path) as f:
            st = json.load(f)
        if st.get("day") == day:
            return st
    except (OSError, ValueError):
        pass
    return {"day": day, "seen": {}, "sent": []}


def save_state(st):
    os.makedirs(STATE_DIR, exist_ok=True)
    with open(os.path.join(STATE_DIR, "state.json"), "w") as f:
        json.dump(st, f)


def eurusd():
    if os.environ.get("EURUSD"):
        return float(os.environ["EURUSD"])
    with urllib.request.urlopen("https://api.frankfurter.app/latest?from=EUR&to=USD", timeout=20) as r:
        return float(json.load(r)["rates"]["USD"])


def notify(topic, title, body, priority="default", tags=""):
    if os.environ.get("NTFY_DRY"):
        print("--- NTFY (dry) ---\n%s\n%s\n---" % (title, body))
        return True
    req = urllib.request.Request("https://ntfy.sh/" + topic, data=body.encode("utf-8"), method="POST")
    req.add_header("Title", title)
    req.add_header("Priority", priority)
    if tags:
        req.add_header("Tags", tags)
    with urllib.request.urlopen(req, timeout=20) as r:
        return 200 <= r.status < 300


def passes_filter(tm):
    """La simulation et l'historique doivent être tous deux favorables. Ce n'est pas une garantie."""
    mc, hist = tm.get("mc") or {}, tm.get("history") or {}
    if tm.get("warnings"):
        return False, "avertissements"
    if not (mc.get("p_target", 0) > mc.get("p_stop", 1)):
        return False, "simulation"
    if mc.get("avg_R", -1) < CFG["min_mc_avg_r"]:
        return False, "R moyen simulé"
    if hist.get("triggered", 0) < CFG["min_hist_trades"]:
        return False, "historique trop court"
    if hist.get("avg_R", -1) <= 0 or hist.get("target", 0) < hist.get("stop", 1):
        return False, "historique"
    return True, ""


def size_cfd(entry, stop, rate):
    """Unités de CFD : plafonnées par la perte max au stop et par l'exposition max."""
    risk = entry - stop
    if risk <= 0:
        return 0.0
    by_loss = CFG["max_loss_eur"] * rate / risk
    by_expo = CFG["max_exposure_eur"] * rate / entry
    step = CFG["unit_step"]
    return math.floor(min(by_loss, by_expo) / step + 1e-9) * step


def paris_time(day, hm):
    dt = datetime.datetime(day.year, day.month, day.day, hm[0], hm[1], tzinfo=NY)
    return dt.astimezone(PARIS).strftime("%H:%M")


def hhmm_to_min(s):
    t = datetime.datetime.strptime(s.strip(), "%I:%M %p")
    return t.hour * 60 + t.minute


def evaluate(symbol, work, now, rate, state):
    """Retourne (ticket|None, motif de rejet)."""
    off_entry, off_tm = os.environ.get("OFFLINE_ENTRY"), os.environ.get("OFFLINE_TM")
    rc, out, _ = run("trader-entry/entry.py", ["check", symbol, "--setup", "orb", "--write", "--json"], work, off_entry)
    entry = parse_json(out)
    if rc != 0 or not entry or entry.get("status") != "triggered":
        return None, "pas de déclenchement"
    trig = entry["trigger"]
    age = now.hour * 60 + now.minute - hhmm_to_min(trig["time"])
    if age > CFG["max_trigger_age_min"] or age < 0:
        return None, "signal trop ancien"
    best = None
    for tgt in CFG["targets"]:
        rc, out, _ = run("trader-exit/exit.py", ["plan", "--stop", "or-mid", "--target", tgt, "--write", "--json"], work)
        plan = parse_json(out)
        if rc != 0 or not plan:
            continue
        rc, out, _ = run("trader-timemachine/timemachine.py", ["run", "--write", "--json"], work, off_tm)
        tm = parse_json(out)
        if rc != 0 or not tm:
            continue
        ok, why = passes_filter(tm)
        if os.environ.get("TEST_FORCE"):
            ok = True
        if ok and (best is None or tm["mc"]["avg_R"] > best[1]["mc"]["avg_R"]):
            best = (plan, tm, tgt)
    if not best:
        return None, "filtre"
    plan, tm, tgt = best
    last = (entry.get("last") or {}).get("close") or plan["entry"]
    if last > plan["entry"] + 0.5 * plan["risk_per_share"] or last >= plan["target"]:
        return None, "prix déjà parti"
    units = size_cfd(plan["entry"], plan["stop"], rate)
    if units < CFG["unit_step"]:
        return None, "taille nulle"
    loss_eur = units * plan["risk_per_share"] / rate
    gain_eur = units * (plan["target"] - plan["entry"]) / rate
    if loss_eur > CFG["max_loss_eur"] + 1e-9:
        return None, "perte trop grande"
    return {
        "symbol": symbol, "plan": plan, "tm": tm, "target_label": tgt, "units": units,
        "expo_eur": units * plan["entry"] / rate, "loss_eur": loss_eur, "gain_eur": gain_eur,
        "last": last,
    }, ""


def format_ticket(t, now, rate):
    p, mc, hist = t["plan"], t["tm"]["mc"], t["tm"]["history"]
    day = now.date()
    lines = [
        "XTB : %s.US" % t["symbol"],
        "Volume : %.2f unite(s)" % t["units"],
        "Entree : ~%.2f USD (dernier cours %.2f)" % (p["entry"], t["last"]),
        "SL : %.2f USD" % p["stop"],
        "TP : %.2f USD (%s)" % (p["target"], t["target_label"]),
        "Exposition : ~%.0f EUR" % t["expo_eur"],
        "Perte au SL : ~%.1f EUR | Gain au TP : ~%.1f EUR" % (t["loss_eur"], t["gain_eur"]),
        "Simulation : TP avant SL %.0f %% / SL avant TP %.0f %%" % (mc["p_target"] * 100, mc["p_stop"] * 100),
        "Historique 60 j : %d TP / %d SL sur %d signaux" % (hist["target"], hist["stop"], hist["triggered"]),
        "Sortie avant %s (heure de Paris)." % paris_time(day, CFG["flat_by"]),
        "N'entre pas si le prix a deja depasse %.2f USD. Le SL n'est pas garanti (gap)." %
        (p["entry"] + 0.5 * p["risk_per_share"]),
        "Verifie sur xStation que le titre existe en CFD, le volume minimum et ton prix reel.",
        "Probabilites du modele, pas une prevision. Aucun ordre n'a ete passe.",
    ]
    return "\n".join(lines)


def main():
    topic = os.environ.get("NTFY_TOPIC", "").strip()
    if not topic and not os.environ.get("NTFY_DRY"):
        log("NTFY_TOPIC absent : ajoute le secret dans les reglages du depot.")
        return 1
    if "--ping" in sys.argv:
        notify(topic, "Test notification", "Les notifications fonctionnent. Aucun ordre n'est passe par ce systeme.")
        log("ping envoye")
        return 0

    env_now = os.environ.get("TRADER_NOW")
    now = (datetime.datetime.strptime(env_now, "%Y-%m-%d %H:%M").replace(tzinfo=NY)
           if env_now else datetime.datetime.now(NY))
    if now.weekday() >= 5:
        log("week-end")
        return 0
    mins = now.hour * 60 + now.minute
    lo, hi = CFG["no_entries_before"], CFG["no_entries_after"]
    if not (lo[0] * 60 + lo[1] <= mins <= hi[0] * 60 + hi[1]):
        log("hors fenetre d'entree")
        return 0

    work = os.path.join(STATE_DIR, "work")
    os.makedirs(os.path.join(work, "trader"), exist_ok=True)
    state = load_state(now.strftime("%Y-%m-%d"))
    if len(state["sent"]) >= CFG["max_trades_per_day"]:
        log("limite de tickets du jour atteinte")
        save_state(state)
        return 0
    spent = sum(s["loss_eur"] for s in state["sent"])

    uni = os.path.join(work, "trader", "universe.txt")
    fresh = os.path.exists(uni) and datetime.date.fromtimestamp(os.path.getmtime(uni)) == datetime.date.today()
    if not fresh and not os.environ.get("OFFLINE_SCAN"):
        rc, _, err = run("trader-scanner/scan.py", ["universe"], work)
        if rc != 0:
            log("univers indisponible")
            return 0

    rc, out, _ = run("trader-scanner/scan.py",
                     ["orb", "--min-price", str(CFG["min_price"]), "--json"], work, os.environ.get("OFFLINE_SCAN"))
    scan = parse_json(out)
    if rc != 0 or not scan:
        log("scan sans resultat")
        save_state(state)
        return 0
    hits = [h for h in scan.get("hits", []) if h["symbol"] not in state["seen"]]
    if os.environ.get("TEST_ONLY"):
        hits = [h for h in hits if h["symbol"] == os.environ["TEST_ONLY"]]
    hits.sort(key=lambda h: -h.get("pct_over", 0))
    log("scan: %d configurations, %d nouvelles" % (scan.get("counts", {}).get("hits", len(scan.get("hits", []))), len(hits)))

    try:
        rate = eurusd()
    except Exception:
        log("taux EUR/USD indisponible : passage annule")
        return 0

    for h in hits[:CFG["max_eval_per_run"]]:
        sym = h["symbol"]
        try:
            ticket, why = evaluate(sym, work, now, rate, state)
        except Exception as e:  # un titre qui échoue ne bloque pas les autres
            ticket, why = None, "erreur %s" % type(e).__name__
        state["seen"][sym] = why or "envoye"
        if not ticket:
            continue
        if spent + ticket["loss_eur"] > CFG["max_daily_loss_eur"]:
            log("plafond de perte journalier atteint")
            break
        notify(topic, "ACHAT CFD %s" % sym, format_ticket(ticket, now, rate), priority="high", tags="chart_with_upwards_trend")
        state["sent"].append({"symbol": sym, "loss_eur": round(ticket["loss_eur"], 2)})
        spent += ticket["loss_eur"]
        log("ticket envoye (%d aujourd'hui)" % len(state["sent"]))
        if len(state["sent"]) >= CFG["max_trades_per_day"]:
            break
    save_state(state)
    return 0


if __name__ == "__main__":
    sys.exit(main())
