"""The morning round where PEOPLE make the picks. Steps, in order:

    python people_round.py pool    # (night.py runs this after the final stage) the overnight policy paints 24 train
                                   # flowers x 6 tries (3 at T=0.85, 3 at T=1.0) -> rounds/people/; AI judges rank them
                                   # ONLY to measure person-AI agreement later (never to choose what people see)
    python tap_server.py           # people tap on their phones (calibration block of 24 shared pairs, then more)
    python people_round.py check   # taps -> pairs + the honest numbers (agreement, biases, raters); says if N is enough
                                   # (add --only <rater id> to keep one rater if raters disagree, )
    python people_round.py train   # RFT: per flower, the painting people preferred most (regularised
                                   # Bradley-Terry over the majority-vote pairs, >= 2 wins and >= 2/3), people only,
                                   # no teacher examples; [--method rpo] = cDPO-RPO with its own settings instead.
                                   # -> eval dev, safety gate (valid rate, AI-judge collapse floor); then the blind
                                   # dev A/B:
    python tap_server.py --mode dev --a <policy> --b people
    python people_round.py gate    # accept iff safety passed AND people prefer it blind on dev (>= 0.5, ties excluded);
                                   # accepted -> manifest checkpoint "after a round of people's picks" (+ taps, people)
Everything is logged to logs/decisions.md. With NIGHT_DRY=1 it works under night/dry/ on the 0.8B model.
"""
import json, math, statistics, sys
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np
from PIL import Image

import night as N

POOL = N.WORK / "rounds" / "people"
TAPS = N.WORK / "taps"
POOL_TRIES = [(0.85, 7000), (0.85, 7000), (0.85, 7000), (1.0, 7001), (1.0, 7001), (1.0, 7001)]
MIN_MS = 600                  # taps faster than this are not a real comparison
MIN_PAIRS, MIN_PROMPTS, CAP_PAIRS = 80, 16, 240     # RPO only
MIN_WINNERS = 12              # RFT needs a clear people's favourite on at least half of the 24 flowers
LABEL = "after a round of people's picks"


def pool_prompts():
    return N.load_split("train")[::4][:24]


def stage_pool(st):
    pol = st["policy"]
    prompts = pool_prompts()
    jobs = [{"key": f"{it['id']}_p{k}", "subject": it["subject"], "seed": seed, "temperature": temp}
            for it in prompts for k, (temp, seed) in enumerate(POOL_TRIES)]
    N.log(f"people pool: policy {pol['name']}, {len(prompts)} flowers x {len(POOL_TRIES)} tries")
    rows = N.generate(pol["adapter"], jobs, POOL / "gen.jsonl", "gen_people_pool.log")
    rows = N.assess(rows, POOL / "img")
    keys = lambda it: [f"{it['id']}_p{k}" for k in range(len(POOL_TRIES))]
    groups = [(it["id"], it["subject"], [(k, rows[k]["png"]) for k in keys(it) if rows[k]["valid"]]) for it in prompts]
    N.judge_groups(groups, POOL / "judge")
    div = {}
    for it in prompts:                                   # near-identical tries waste taps
        ims = [_small(rows[k]["png"]) for k in keys(it) if rows[k]["valid"]]
        d = [float(np.abs(a - b).mean()) for i, a in enumerate(ims) for b in ims[i + 1:]]
        div[it["id"]] = {"valid": len(ims), "min_pair_diff": round(min(d), 4) if d else None,
                         "mean_pair_diff": round(sum(d) / len(d), 4) if d else None}
    near_dup = sum(1 for v in div.values() if v["min_pair_diff"] is not None and v["min_pair_diff"] < 0.02)
    summary = {"policy": pol["name"], "n": len(rows), "valid": sum(r["valid"] for r in rows.values()),
               "flowers_with_2plus_valid": sum(1 for v in div.values() if v["valid"] >= 2),
               "flowers_with_a_near_duplicate_pair": near_dup, "diversity": div}
    (POOL / "pool.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    N.decide(f"people pool ready: {summary['valid']}/{summary['n']} valid, {summary['flowers_with_2plus_valid']} flowers "
             f"tappable, {near_dup} with a near-duplicate pair (policy {pol['name']}).")


def _small(png):
    return np.asarray(Image.open(png).convert("L").resize((128, 128)), dtype=np.float32) / 255.0


def _img_stats(png):
    im = np.asarray(Image.open(png).convert("RGB").resize((128, 128)), dtype=np.float32) / 255.0
    mx, mn = im.max(2), im.min(2)
    sat = np.where(mx > 0, (mx - mn) / np.maximum(mx, 1e-6), 0)
    return float(im.mean()), float(sat.mean())


# --------------------------------------------------------------------------------------------------- check
def bt_winners(pairs, min_rate=2 / 3, strict=True):
    """per flower, L2-regularised Bradley-Terry (theta ~ N(0, 1)) over the majority-vote pairs; the #1 painting is
    a winner only if it was compared m >= 2 times, won k >= 2 and k/m >= min_rate (strict) or > min_rate (not strict).
    Ties in theta are broken by k/m, then wins - losses. Returns ({subject: winner key}, {subject: records})."""
    winners, recs = {}, {}
    for subj, ps in _by(pairs, "subject").items():
        keys = sorted({k for q in ps for k in (q["w"], q["l"])})
        ix = {k: i for i, k in enumerate(keys)}
        th = np.zeros(len(keys))
        for _ in range(500):                              # gradient ascent on a concave objective (tiny problem)
            g = -th.copy()
            for q in ps:
                i, j = ix[q["w"]], ix[q["l"]]
                pr = 1 / (1 + math.exp(-(th[i] - th[j])))
                g[i] += 1 - pr
                g[j] -= 1 - pr
            th += 0.1 * g
        rec = {k: [0, 0] for k in keys}
        for q in ps:
            rec[q["w"]][0] += 1
            rec[q["w"]][1] += 1
            rec[q["l"]][1] += 1
        best = max(keys, key=lambda k: (round(th[ix[k]], 6), rec[k][0] / rec[k][1], 2 * rec[k][0] - rec[k][1]))
        k_, m_ = rec[best]
        ok = m_ >= 2 and k_ >= 2 and (k_ / m_ >= min_rate if strict else k_ / m_ > min_rate)
        recs[subj] = {"best": best, "wins": k_, "of": m_, "theta": round(float(th[ix[best]]), 3), "winner": ok}
        if ok:
            winners[subj] = best
    return winners, recs


def check(write=True, only=None):
    taps = [t for t in N.read_jsonl(TAPS / "taps.jsonl") if t.get("round") == "people"]
    rows = {r["key"]: r for r in N.read_jsonl(POOL / "gen.jsonl")}
    meta = {k: json.loads((POOL / "img" / f"{k}.render.json").read_text(encoding="utf-8")) for k in rows
            if (POOL / "img" / f"{k}.render.json").exists()}
    ai = {}
    for p in (POOL / "judge").glob("*/result.json"):
        ai.update(json.loads(p.read_text(encoding="utf-8"))["cons"])
    rep = {"raw_taps": len(taps), "skips": sum(t["choice"] == "skip" for t in taps),
           "too_fast": sum(t["choice"] != "skip" and t["ms"] < MIN_MS for t in taps)}
    real = [t for t in taps if t["choice"] != "skip" and t["ms"] >= MIN_MS]
    # raters: (position bias / speed-tapping)
    raters, dropped = {}, set()
    for c, ts in _by(real, "client").items():
        p_top = sum(t["choice"] == "a" for t in ts) / len(ts)
        med = statistics.median(t["ms"] for t in ts)
        raters[c] = {"taps": len(ts), "p_top": round(p_top, 2), "median_ms": int(med)}
        # position bias: beyond 0.15 AND beyond 2.58 standard errors (two-sided p < 0.01), so an honest rater with
        # 30-50 taps is not dropped by chance (a fixed 0.15 cut flags ~10% of honest raters at 30 taps)
        if (len(ts) >= 30 and abs(p_top - 0.5) > max(0.15, 2.58 * 0.5 / math.sqrt(len(ts)))) or med < 800:
            dropped.add(c)
    rep["raters"], rep["raters_dropped"] = raters, sorted(dropped)
    use = [t for t in real if t["client"] not in dropped]
    if only:                               # raters disagree (< 60%) -> train on one consistent rater
        use = [t for t in use if t["client"] == only]
        rep["only_rater"] = only
    # per unordered pair: votes per key
    votes = defaultdict(Counter)
    subj = {}
    for t in use:
        pk = tuple(sorted((t["a"], t["b"])))
        votes[pk][t["a"] if t["choice"] == "a" else t["b"]] += 1
        subj[pk] = t["subject"]
    pairs = []
    for pk, v in votes.items():
        x, y = pk
        if v[x] == v[y]:
            continue
        w, l = (x, y) if v[x] > v[y] else (y, x)
        pairs.append({"subject": subj[pk], "chosen": rows[w]["code"], "rejected": rows[l]["code"], "kind": "people",
                      "w": w, "l": l, "votes": v[w], "against": v[l]})
    rep["pairs"] = len(pairs)
    rep["ties_dropped"] = sum(1 for v in votes.values() if len(v) == 2 and len(set(v.values())) == 1)
    rep["flowers"] = len({p["subject"] for p in pairs})
    rep["people"] = len({t["client"] for t in use})
    rep["taps_used"] = len(use)
    # person-person agreement on the shared calibration pairs (every pair of raters who both answered it)
    calib = [t for t in use if t.get("block") == "calib"]
    agree = n_pp = 0
    for pk, ts in _by(calib, lambda t: tuple(sorted((t["a"], t["b"])))).items():
        picks = [(t["client"], t["a"] if t["choice"] == "a" else t["b"]) for t in ts]
        for i in range(len(picks)):
            for j in range(i + 1, len(picks)):
                if picks[i][0] != picks[j][0]:
                    n_pp += 1
                    agree += picks[i][1] == picks[j][1]
    rep["person_person_agreement"] = {"agree": agree, "n": n_pp}
    # person (majority) vs AI judges, on every aggregated pair the AI judges scored
    a_ai = n_ai = 0
    for p in pairs:
        if p["w"] in ai and p["l"] in ai and ai[p["w"]]["score"] is not None and ai[p["l"]]["score"] is not None \
                and ai[p["w"]]["score"] != ai[p["l"]]["score"]:
            n_ai += 1
            a_ai += ai[p["w"]]["score"] < ai[p["l"]]["score"]
    rep["person_ai_agreement"] = {"agree": a_ai, "n": n_ai}
    # the same on the shared calibration pairs only (random pairs; the training block is Swiss = close pairs)
    calib_keys = {tuple(sorted((t["a"], t["b"]))) for t in calib}
    a_c = n_c = 0
    for p in pairs:
        if tuple(sorted((p["w"], p["l"]))) in calib_keys and p["w"] in ai and p["l"] in ai \
                and ai[p["w"]]["score"] is not None and ai[p["l"]]["score"] is not None \
                and ai[p["w"]]["score"] != ai[p["l"]]["score"]:
            n_c += 1
            a_c += ai[p["w"]]["score"] < ai[p["l"]]["score"]
    rep["person_ai_agreement_shared"] = {"agree": a_c, "n": n_c}
    # length and simple visual biases of the people's winners
    if pairs:
        st = {k: _img_stats(meta[k]["png"]) for p in pairs for k in (p["w"], p["l"]) if meta.get(k, {}).get("png")}
        def frac(f):
            v = [f(p) for p in pairs if p["w"] in st and p["l"] in st]
            return round(sum(v) / len(v), 2) if v else None
        rep["winner_is_darker"] = frac(lambda p: st[p["w"]][0] < st[p["l"]][0])
        rep["winner_is_more_saturated"] = frac(lambda p: st[p["w"]][1] > st[p["l"]][1])
        rep["winner_covers_more"] = frac(lambda p: (meta[p["w"]].get("coverage") or 0) > (meta[p["l"]].get("coverage") or 0))
        rep["winner_minus_loser_tokens"] = round(statistics.mean(rows[p["w"]]["n_tokens"] - rows[p["l"]]["n_tokens"]
                                                                 for p in pairs))
    rep["enough_to_train_rpo"] = rep["pairs"] >= MIN_PAIRS and rep["flowers"] >= MIN_PROMPTS
    # RFT set: one people's favourite per flower; relax once to k/m > 1/2 if fewer than MIN_WINNERS
    winners, recs = bt_winners(pairs)
    rep["rft_rule"] = "#1 by regularised Bradley-Terry, >= 2 wins and >= 2/3 of its comparisons"
    if len(winners) < MIN_WINNERS:
        w2, r2 = bt_winners(pairs, min_rate=0.5, strict=False)
        if len(w2) > len(winners):
            winners, recs = w2, r2
            rep["rft_rule"] = "#1 by regularised Bradley-Terry, >= 2 wins and > 1/2 of its comparisons (relaxed, )"
    rep["rft_winners"] = len(winners)
    rep["rft_records"] = {s_: f"{r['wins']}/{r['of']}" + ("" if r["winner"] else " (not used)") for s_, r in recs.items()}
    rep["enough_to_train"] = len(winners) >= MIN_WINNERS
    rft = [{"subject": s_, "code": rows[k]["code"], "kind": "people", "key": k} for s_, k in sorted(winners.items())]
    if write:
        with open(TAPS / "rft_people.jsonl", "w", encoding="utf-8") as f:
            f.writelines(json.dumps(x) + "\n" for x in rft)
        with open(TAPS / "pairs_people.jsonl", "w", encoding="utf-8") as f:
            f.writelines(json.dumps(p) + "\n" for p in pairs)
        (TAPS / "check.json").write_text(json.dumps(rep, indent=1), encoding="utf-8")
    print(json.dumps(rep, indent=1))
    warn = [k for k in ("winner_is_darker", "winner_is_more_saturated", "winner_covers_more")
            if rep.get(k) is not None and rep[k] > 0.75]
    if warn:
        print("WARNING: one simple visual cue predicts > 75% of picks:", warn,
              "-> look at the dev paintings on the projector before accepting.")
    if not rep["enough_to_train"]:
        print(f"NOT ENOUGH for RFT: {rep['rft_winners']} flowers have a clear people's favourite, need {MIN_WINNERS} "
              ". Take ~5 more minutes of taps, or skip training and show the agreement numbers.")
    return rep, pairs


def _by(items, key):
    out = defaultdict(list)
    for t in items:
        out[key(t) if callable(key) else t[key]].append(t)
    return out


# --------------------------------------------------------------------------------------------------- train
def _archive_previous_people():
    """eval_ckpt/compare cache by name: a second people training must not reuse the first one's paintings or judging.
    Earlier outputs are moved (never deleted) to <name>_<HHMMSS>."""
    import shutil, time
    tag = time.strftime("%H%M%S")
    for p_ in (N.WORK / "eval" / "people", N.WORK / "eval" / "_judge" / "dev_people",
               N.WORK / "eval" / "compare_dev_people.json"):
        if p_.exists():
            dst = p_.with_name(f"{p_.stem}_{tag}{p_.suffix}")
            shutil.move(str(p_), str(dst))
            print(f"archived earlier {p_.name} -> {dst.name}")


def stage_train(st, only=None, method="rft"):
    rep, pairs = check(only=only)
    pol = st["policy"]
    out = N.WORK / "checkpoints" / "people"
    if (method == "rft" and rep["enough_to_train"]) or (method == "rpo" and rep["enough_to_train_rpo"]):
        _archive_previous_people()
    if method == "rft":
        if not rep["enough_to_train"]:
            sys.exit(f"only {rep['rft_winners']} people's favourites (need {MIN_WINNERS}); not training")
        data = TAPS / "rft_people.jsonl"
        n_w = rep["rft_winners"]
        args = ["--lr", "1.5e-5", "--epochs", "2" if n_w >= 16 else "3", "--accum", "4", "--warmup", "0.15",
                "--wd", "0.01", "--clip", "1.0", "--max_len", "4608"]
        N.decide(f"people round: RFT on {n_w} people's favourites (one per flower; {rep['rft_rule']}; from "
                 f"{rep['taps_used']} taps by {rep['people']} people; no AI-judged or teacher data), from "
                 f"{pol['name']}: {' '.join(args)}.")
        N.sh(["train.py", "sft", "--data", data, "--out", out, "--init", pol["adapter"], "--model", N.MODEL, *args],
             N.WORK / "logs" / "train_people.log")
        _eval_and_safety(st, rep, n_w, "rft")
        return
    if not rep["enough_to_train_rpo"]:
        sys.exit("not enough pairs; not training")
    # revision of the RPO settings + length-ratio filter (summed log-probs must not become a length reward)
    pairs = [q for q in pairs if max(len(q["chosen"]), len(q["rejected"])) <= 1.5 * max(1, min(len(q["chosen"]),
                                                                                         len(q["rejected"])))]
    if len(pairs) > CAP_PAIRS:            # unanimous multi-vote pairs first, then round-robin over flowers
        pairs.sort(key=lambda p: (-(p["votes"] >= 2 and p["against"] == 0), -p["votes"]))
        keep, by = [], _by(pairs, "subject")
        while len(keep) < CAP_PAIRS:
            for s in list(by):
                if by[s] and len(keep) < CAP_PAIRS:
                    keep.append(by[s].pop(0))
        pairs = keep
    data = TAPS / "pairs_people_train.jsonl"
    data.write_text("".join(json.dumps(p) + "\n" for p in pairs), encoding="utf-8")
    args = ["--lr", "5e-6", "--beta", "0.05", "--rpo_alpha", "0.75", "--label_smoothing", "0.15", "--epochs", "1",
            "--accum", "8", "--warmup", "0.15", "--lr_floor", "0.0", "--max_len", "4608"]
    N.decide(f"people round: training on {len(pairs)} people-only pairs ({rep['taps_used']} taps by {rep['people']} "
             f"people), RPO from {pol['name']}: {' '.join(args)}.")
    N.sh(["train.py", "rpo", "--data", data, "--out", out, "--init", pol["adapter"], "--model", N.MODEL, *args],
         N.WORK / "logs" / "train_people.log")
    _eval_and_safety(st, rep, len(pairs), "rpo")


def _eval_and_safety(st, rep, n_items, method):
    pol = st["policy"]
    out = N.WORK / "checkpoints" / "people"
    _, stats = N.eval_ckpt("people", out)
    pst = st["stats"][pol["name"]]
    w = N.compare([pol["name"], "people"], tag="people")
    ai_dev = w[f"consensus:people>{pol['name']}"]
    safety = []
    if stats["dev_valid"] < pst["dev_valid"] - 2 / 32 - 1e-9:
        safety.append(f"dev valid rate fell {pst['dev_valid']:.2f} -> {stats['dev_valid']:.2f}")
    if ai_dev is None or ai_dev < 0.375:
        safety.append(f"AI-judge dev win rate {ai_dev} < 0.375 (collapse floor)")
    st["people"] = {"adapter": str(out), "stats": stats, "ai_dev": ai_dev, "safety": safety, "check": rep,
                    "pairs": rep["pairs"], "train_items": n_items, "method": method, "from": pol["name"]}
    N.save(st)
    N.decide(f"people round: candidate dev valid {stats['dev_valid']:.2f} (policy {pst['dev_valid']:.2f}), AI dev win "
             f"rate vs policy {ai_dev}; safety {'PASSED' if not safety else 'FAILED: ' + '; '.join(safety)}.")
    print(f"next: python tap_server.py --mode dev --a {pol['name']} --b people   (2-3 people, all 16 dev flowers), "
          "then python people_round.py gate")


# ---------------------------------------------------------------------------------------------------- gate
def stage_gate(st):
    pr = st["people"]
    prev = pr["from"]
    name = f"{prev}_vs_people"
    taps = [t for t in N.read_jsonl(TAPS / "dev_taps.jsonl") if t.get("round") == name]
    real = [t for t in taps if t["choice"] != "skip" and t["ms"] >= MIN_MS]
    win = sum((t["a"] if t["choice"] == "a" else t["b"]).startswith("people|") for t in real)
    n = len(real)
    blind = {"people_wins": win, "votes": n, "skips": sum(t["choice"] == "skip" for t in taps),
             "raters": len({t["client"] for t in real})}
    ok = not pr["safety"] and n >= 8 and win / n >= 0.5
    rep = pr["check"]
    people_info = {"accepted": ok, "taps": rep["taps_used"], "people": rep["people"], "pairs": pr["pairs"],
                   "method": pr.get("method"), "trained_on": pr.get("train_items"),
                   "person_person_agreement": rep["person_person_agreement"],
                   "person_ai_agreement": rep["person_ai_agreement"],
                   "person_ai_agreement_shared": rep.get("person_ai_agreement_shared"), "blind_dev": blind,
                   "ai_dev_winrate_vs_previous": pr["ai_dev"], "safety": pr["safety"],
                   "note": "Trained only on people's taps (no AI-judged pairs, no teacher examples); method rft = "
                           "fine-tuned on one people's favourite per flower. Blind dev = people picking between "
                           "the previous and the new model's first try on 16 flowers that are not in the test set."}
    if ok:
        st["policy"] = {"name": "people", "adapter": pr["adapter"]}
        st["accepted"].append({"name": "people", "adapter": pr["adapter"], "label": LABEL,
                               "extra": {"taps": rep["taps_used"], "people": rep["people"], "judge": "people"}})
        st["stats"]["people"] = pr["stats"]
    N.save(st)
    N.decide(f"people round gate: blind dev {win}/{n} for the new model, safety {pr['safety'] or 'ok'} -> "
             f"{'ACCEPT' if ok else 'REJECT (policy stays ' + prev + ')'}.")
    N.publish(st)
    ex = st["accepted"][0]["name"]
    chain = list(dict.fromkeys(["base", ex, prev, "people"]))
    w = N.compare(chain, split="test", judges=("judge_a", "judge_a", "judge_b"), tag="people_final", seeds=[1000])
    people_info["test_ai"] = {"people_over_base": w.get("consensus:people>base"),
                              "people_over_base_counts": w.get("n:consensus:people>base"),
                              f"people_over_{prev}": w.get(f"consensus:people>{prev}"),
                              f"people_over_{prev}_counts": w.get(f"n:consensus:people>{prev}"),
                              "people_over_examples": w.get(f"consensus:people>{ex}"),
                              "people_over_examples_counts": w.get(f"n:consensus:people>{ex}"),
                              "note": "counts = [wins, comparisons]; held-out test flowers, first try, AI judges"}
    man_p = N.RUN_ASSETS / "manifest.json"
    man = json.loads(man_p.read_text(encoding="utf-8"))
    man["people"] = people_info
    man_p.write_text(json.dumps(man, indent=1), encoding="utf-8")
    # the same record next to the round, without taps or rater ids, for the archive and report.py
    (POOL / "summary.json").write_text(json.dumps(people_info, indent=1), encoding="utf-8")
    print(json.dumps(people_info, indent=1))


def main():
    st = N.state()
    cmd = sys.argv[1] if len(sys.argv) > 1 else "check"
    only = sys.argv[sys.argv.index("--only") + 1] if "--only" in sys.argv else None   # one rater's id (see check)
    if cmd == "pool":
        stage_pool(st)
    elif cmd == "check":
        check(only=only)
    elif cmd == "train":
        method = sys.argv[sys.argv.index("--method") + 1] if "--method" in sys.argv else "rft"
        stage_train(st, only=only, method=method)
    elif cmd == "gate":
        stage_gate(st)
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
