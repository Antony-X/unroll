"""Overnight orchestrator (resumable). Every GPU step runs as its own subprocess; state lives in night/state.json and
every decision is appended to night/logs/decisions.md.

    python night.py            # run / resume all stages until the deadline
Stages:
  base_eval   base model paints dev (2 seeds) + test (2 seeds)            -> eval/base/
  sft         Stage A SFT on data/sft_starter.jsonl, adapters at epoch 2 and 3
  sft_eval    epoch2 + epoch3 paint dev + test; dev listwise judging base/e2/e3 -> pick the SFT checkpoint
  round r     policy paints 32 train prompts x 8 -> gates -> Judge A x2 + Judge B x1 rank each group -> RPO pairs / RFT
              winners -> train -> candidate paints dev + test -> dev judging vs policy -> accept or roll back.
              Round 1 is the RFT-continue vs RPO ablation (same samples, same judge calls); the winner method is
              used for the later rounds.
  final       test sheets for every accepted checkpoint, manifest (<run>/run_assets/).
Every deviation from the plan is written to decisions.md.
"""
import json, math, os, random, re, shutil, subprocess, sys, time, zlib
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

from common import NIGHT, code_gate, load_split as _load_split
from judge import consensus, rank_group
from render import render_many

PY = sys.executable
SCRIPTS = Path(__file__).resolve().parent
DRY = os.environ.get("NIGHT_DRY") == "1"      # integration test: 0.8B model, tiny sizes, everything under night/dry/
WORK = NIGHT / "dry" if DRY else NIGHT
MODEL = "0.8b" if DRY else "9b"
STATE = WORK / "state.json"
LOG = WORK / "logs" / "night.log"
DECISIONS = WORK / "logs" / "decisions.md"
RUN_ASSETS = WORK / "run_assets"
DEADLINE = os.environ.get("NIGHT_DEADLINE", "07:25")   # rounds must END by this local time (estimate); then final
ROUND_PROMPTS, TRIES, ROUND_TEMP, EVAL_TEMP = (4, 4, 0.85, 0.8) if DRY else (28, 8, 0.85, 0.8)
MAX_ROUNDS = 2 if DRY else 99
EVAL_SEEDS = [1000, 1001]
MIN_COV, MIN_SHAPES = 0.04, 3

SFT_ARGS = ["--rank", "32", "--alpha", "64", "--dropout", "0.05", "--lr", "1e-4", "--wd", "0.01", "--warmup", "0.1",
            "--lr_floor", "0.1", "--epochs", "3", "--accum", "8", "--max_len", "4608", "--save_epochs", "2"]
RPO_ARGS = ["--lr", "1.5e-5", "--beta", "0.15", "--rpo_alpha", "0.3", "--epochs", "2", "--accum", "8",
            "--warmup", "0.1", "--max_len", "4608"]
RFT_ARGS = ["--lr", "3e-5", "--epochs", "2", "--accum", "8", "--warmup", "0.1", "--wd", "0.01", "--max_len", "4608"]


def load_split(name):
    items = _load_split(name)
    return items[:4] if DRY and name != "train" else items


# ----------------------------------------------------------------------------------------------------------- utils
def log(msg):
    line = f"[{datetime.now():%H:%M:%S}] {msg}"
    print(line, flush=True)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def decide(msg):
    log("DECISION: " + msg)
    with open(DECISIONS, "a", encoding="utf-8") as f:
        f.write(f"- {datetime.now():%Y-%m-%d %H:%M} {msg}\n")


def state():
    return json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {"done": [], "policy": None,
                                                                                  "accepted": [], "method": None}


def save(st):
    STATE.write_text(json.dumps(st, indent=1), encoding="utf-8")


def sh(args, logfile):
    """Run a script as a subprocess, its output appended to logfile. Raises on failure."""
    log("run: " + " ".join(str(a) for a in args))
    with open(logfile, "a", encoding="utf-8") as f:
        r = subprocess.run([PY, *map(str, args)], cwd=SCRIPTS, stdout=f, stderr=subprocess.STDOUT)
    if r.returncode != 0:
        raise RuntimeError(f"{args[0]} failed (rc={r.returncode}), see {logfile}")


def past_deadline(expected_s=0):
    """True if a stage expected to take expected_s seconds would end after DEADLINE (local time, before noon)."""
    h, m = map(int, DEADLINE.split(":"))
    end = datetime.fromtimestamp(time.time() + expected_s)
    return end.hour < 12 and (end.hour, end.minute) >= (h, m)


def read_jsonl(p):
    p = Path(p)
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()] if p.exists() else []


# ------------------------------------------------------------------------------------------ generate + assess
def generate(adapter, jobs, out, logname):
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    jf = out.with_suffix(".jobs.json")
    jf.write_text(json.dumps(jobs), encoding="utf-8")
    args = ["gen.py", "--jobs", jf, "--out", out, "--model", MODEL]
    if adapter:
        args += ["--adapter", adapter]
    sh(args, WORK / "logs" / logname)
    rows = {r["key"]: r for r in read_jsonl(out)}
    missing = [j["key"] for j in jobs if j["key"] not in rows]
    if missing:
        raise RuntimeError(f"generation missing {len(missing)} keys")
    return rows


def assess(rows, img_dir):
    """Code gate -> render -> pixel gate. Adds 'valid', 'why', 'png', 'coverage', 'shapes' to each row (in place)."""
    img_dir = Path(img_dir)
    img_dir.mkdir(parents=True, exist_ok=True)
    todo = []
    for k, r in rows.items():
        if "valid" in r:
            continue
        if not r["finished"]:
            r.update(valid=False, why="truncated (no end token)")
            continue
        ok, why = code_gate(r["code"])
        if not ok:
            r.update(valid=False, why="gate: " + why)
            continue
        if (img_dir / f"{k}.png").exists() and (img_dir / f"{k}.render.json").exists():
            rr = json.loads((img_dir / f"{k}.render.json").read_text(encoding="utf-8"))
            r.update(rr)
            continue
        todo.append((k, r["code"]))
    if todo:
        rep = render_many(todo, img_dir, pages=10, log=False)
        for k, rr in rep.items():
            res = {"render_ok": rr["ok"], "coverage": rr["coverage"], "shapes": rr["shapes"], "stage": rr["stage"]}
            if not rr["ok"]:
                res.update(valid=False, why=f"render: {rr['stage']}")
            elif (rr["coverage"] or 0) < MIN_COV or (rr["shapes"] or 0) < MIN_SHAPES:
                res.update(valid=False, why="blank or tiny", png=str(img_dir / f"{k}.png"))
            else:
                res.update(valid=True, why="", png=str(img_dir / f"{k}.png"))
            rows[k].update(res)
            (img_dir / f"{k}.render.json").write_text(json.dumps(res), encoding="utf-8")
    return rows


def judge_groups(groups, workdir, judges=("judge_a", "judge_a", "judge_b"), workers=8):
    """groups: list of (gid, subject, [(key, png)]). Returns {gid: {key: consensus dict}} (+ raw)."""
    workdir = Path(workdir)

    def one(g):
        gid, subject, items = g
        cache = workdir / gid / "result.json"
        if cache.exists():
            return gid, json.loads(cache.read_text(encoding="utf-8"))
        if not items:
            return gid, {"cons": {}, "raw": None, "keys": []}
        seed = zlib.crc32((workdir.name + "/" + gid).encode()) % 100000
        res = rank_group(subject, [p for _, p in items], judges=judges, seed=seed, workdir=workdir / gid)
        cons = consensus(res, len(items))
        out = {"cons": {items[i][0]: cons[i] for i in range(len(items))}, "raw": res,
               "keys": [k for k, _ in items]}
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps(out), encoding="utf-8")
        return gid, out

    with ThreadPoolExecutor(workers) as ex:
        return dict(ex.map(one, groups))


# --------------------------------------------------------------------------------------------------- eval
def eval_jobs():
    jobs = []
    for split in ("dev", "test"):
        for it in load_split(split):
            for s in EVAL_SEEDS:
                jobs.append({"key": f"{it['id']}_s{s - 1000}", "subject": it["subject"], "seed": s,
                             "temperature": EVAL_TEMP})
    return jobs


def eval_ckpt(name, adapter):
    """Generate + assess dev and test paintings for one checkpoint (cached in eval/<name>/)."""
    d = WORK / "eval" / name
    rows = generate(adapter, eval_jobs(), d / "gen.jsonl", f"gen_eval_{name}.log")
    rows = assess(rows, d / "img")
    (d / "assessed.json").write_text(json.dumps(rows), encoding="utf-8")
    dev = [r for k, r in rows.items() if k.startswith("dev")]
    stats = {"dev_valid": sum(r["valid"] for r in dev) / len(dev),
             "dev_median_tokens": sorted(r["n_tokens"] for r in dev)[len(dev) // 2],
             "test_valid": sum(r["valid"] for k, r in rows.items() if k.startswith("test"))
                           / max(1, sum(1 for k in rows if k.startswith("test")))}
    log(f"eval {name}: {stats}")
    return rows, stats


def compare(names, split="dev", judges=("judge_a", "judge_a", "judge_b"), tag=None, seeds=None):
    """Listwise judging per prompt over all paintings of the named checkpoints, then pairwise win rates.
    Invalid paintings rank below every valid one. Returns {(A, B): win rate of A over B} per judge-set."""
    tag = tag or "_vs_".join(names)
    seeds = seeds or EVAL_SEEDS
    rows = {n: json.loads((WORK / "eval" / n / "assessed.json").read_text(encoding="utf-8")) for n in names}
    groups = []
    for it in load_split(split):
        items = []
        for n in names:
            for s in seeds:
                k = f"{it['id']}_s{s - 1000}"
                r = rows[n][k]
                if r["valid"]:
                    items.append((f"{n}|{k}", r["png"]))
        groups.append((it["id"], it["subject"], items))
    res = judge_groups(groups, WORK / "eval" / "_judge" / f"{split}_{tag}", judges=judges)
    wins = {}
    per_judge_names = ["consensus"] + sorted(set(judges))
    for jn in per_judge_names:
        for a in names:
            for b in names:
                if a == b:
                    continue
                w = t = 0.0
                for it in load_split(split):
                    g = res[it["id"]]
                    for sa in seeds:
                        for sb in seeds:
                            ka, kb = f"{a}|{it['id']}_s{sa - 1000}", f"{b}|{it['id']}_s{sb - 1000}"
                            xa, xb = _score(g, ka, jn), _score(g, kb, jn)
                            if xa is None and xb is None:
                                continue
                            t += 1
                            w += 1.0 if xa < xb else 0.5 if xa == xb else 0.0
                wins[f"{jn}:{a}>{b}"] = round(w / t, 3) if t else None
                wins[f"n:{jn}:{a}>{b}"] = [w, t]          # raw counts: wins (ties count 0.5) out of t comparisons
    log(f"compare {tag} on {split}: " + json.dumps({k: v for k, v in wins.items() if k.startswith("consensus")}))
    (WORK / "eval" / f"compare_{split}_{tag}.json").write_text(json.dumps(wins, indent=1), encoding="utf-8")
    return wins


def _score(g, key, jn):
    """Lower is better; invalid (not judged) = +inf; None if the key does not exist at all."""
    cons = g.get("cons", {})
    if key not in cons:
        return math.inf
    c = cons[key]
    if jn == "consensus":
        return c["score"] if c["score"] is not None else math.inf
    if g.get("raw") is None:
        return c["score"]
    keys = g["keys"]
    i = keys.index(key)
    vals = [r[i] if isinstance(r, dict) and i in r else (r.get(str(i)) if r else None)
            for jn2, r in zip(g["raw"]["judges"], g["raw"]["ranks"]) if jn2 == jn]
    vals = [v for v in vals if v is not None]
    return sum(vals) / len(vals) if vals else math.inf


# ------------------------------------------------------------------------------------------------- stages
def stage_base_eval(st):
    _, stats = eval_ckpt("base", None)
    st["stats"] = st.get("stats", {}) | {"base": stats}


def stage_sft(st):
    out = WORK / "checkpoints" / "sft"
    data = NIGHT / "data" / "sft_starter.jsonl"
    args = SFT_ARGS
    if DRY:
        rows = read_jsonl(data)[:16]
        data = WORK / "sft_dry.jsonl"
        data.parent.mkdir(parents=True, exist_ok=True)
        data.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
        args = [*SFT_ARGS[:SFT_ARGS.index("--epochs")], "--epochs", "2", "--accum", "8", "--max_len", "4608",
                "--save_epochs", "1"]
    sh(["train.py", "sft", "--data", data, "--out", out, "--model", MODEL, *args],
       WORK / "logs" / "train_sft.log")


def stage_sft_eval(st):
    ck = WORK / "checkpoints" / "sft"
    _, s2 = eval_ckpt("sft_e2", ck / ("epoch1" if DRY else "epoch2"))
    _, s3 = eval_ckpt("sft_e3", ck)
    w = compare(["base", "sft_e2", "sft_e3"], tag="sft")
    e3_over_e2 = w["consensus:sft_e3>sft_e2"]
    pick = "sft_e3" if (e3_over_e2 is None or e3_over_e2 >= 0.5) else "sft_e2"   # None = nothing valid to compare
    st["policy"] = {"name": pick, "adapter": str(ck if pick == "sft_e3" else ck / ("epoch1" if DRY else "epoch2"))}
    st["accepted"].append(st["policy"])
    st["stats"] = st.get("stats", {}) | {"sft_e2": s2, "sft_e3": s3}
    decide(f"Stage A: picked {pick} (dev win rate e3 over e2 = {e3_over_e2}; e2 over base = "
           f"{w['consensus:sft_e2>base']}, e3 over base = {w['consensus:sft_e3>base']}; dev valid e2 {s2['dev_valid']:.2f}"
           f" e3 {s3['dev_valid']:.2f}).")


def round_prompts(r):
    items = load_split("train")
    order = list(range(len(items)))
    random.Random(0).shuffle(order)
    start = ((r - 1) * ROUND_PROMPTS) % len(items)
    idx = [order[(start + i) % len(items)] for i in range(ROUND_PROMPTS)]
    return [items[i] for i in idx]


def starter_by_subject():
    out = {}
    for row in read_jsonl(NIGHT / "data" / "sft_starter.jsonl"):
        out.setdefault(row["subject"], []).append(row)
    return out


JUDGE_A_ONLY_BAR = 1.5
JUDGE_B_MISSING = []          # prompt ids judged without Judge B in the last select() call (contingency rule used)


def select(rows, judged, prompts, rng, r):
    """selection rules. Returns (rft_winners, fresh_pairs, teacher_pairs)."""
    JUDGE_B_MISSING.clear()
    winners, fresh, teacher = [], [], []
    starters = starter_by_subject()
    for it in prompts:
        keys = [f"{it['id']}_t{k}" for k in range(TRIES)]
        cons = judged[it["id"]]["cons"]
        valid = sorted([k for k in keys if k in cons and cons[k]["score"] is not None], key=lambda k: cons[k]["score"])
        # failed but complete sketches (code gate, crash, blank/tiny) are the clearest negatives; truncated ones are
        # excluded (no end token, so appending one would misrepresent them)
        fails = [k for k in keys if not rows[k]["valid"] and rows[k]["finished"] and rows[k]["code"].strip()]

        # Contingency (added 04:06 after the Judge B outage, used only for a group where Judge B gave no ranking): Judge A
        # alone decides: Judge A avg <= JUDGE_A_ONLY_BAR for a good painting, gap >= 4 for a valid rejected. On round 1
        # (Judge A-only vs repaired rankings) bar 1.5 gave 30 winners, 25 shared with the 35 chosen with Judge B.
        no_judge_b = bool(cons) and all(cons[k]["judge_b"] is None for k in cons)
        if no_judge_b:
            JUDGE_B_MISSING.append(it["id"])

        def good(k, cx, ne):
            c = cons[k]
            if no_judge_b:
                return c["judge_a"] is not None and c["judge_a"] <= min(cx, JUDGE_A_ONLY_BAR) and c["flower"] is True
            return (c["judge_a"] is not None and c["judge_a"] <= cx and c["judge_b"] is not None and c["judge_b"] <= ne
                    and c["flower"] is True)

        # RFT winners: top-1 if judge_a<=2.5 and judge_b<=2 and flower; top-2 only if both satisfy <=2.0 on both
        if valid and good(valid[0], 2.5, 2):
            winners.append(valid[0])
            if len(valid) > 1 and good(valid[0], 2.0, 2.0) and good(valid[1], 2.0, 2.0):
                winners.append(valid[1])
        # RPO fresh pairs: up to 2 per prompt; the chosen must be a good painting; the rejected is a failed sketch or a
        # valid one ranked >= 4 places lower by BOTH Judge A (avg) and Judge B; length guard 1.5x for valid rejecteds
        chosen = [k for k in valid[:2] if good(k, 2.5, 2)]
        if chosen:
            losers = fails + list(reversed(valid))
            used = set()
            for w_ in (chosen + chosen)[:2]:
                for l_ in losers:
                    if l_ in used or l_ == w_ or l_ in chosen:
                        continue
                    if rows[l_]["valid"]:
                        cw, cl = cons[w_], cons[l_]
                        if no_judge_b:
                            if not cl["judge_a"] - cw["judge_a"] >= 4:
                                continue
                        elif not (cl["judge_a"] - cw["judge_a"] >= 4 and cl["judge_b"] - cw["judge_b"] >= 4):
                            continue
                        if rows[w_]["n_tokens"] > 1.5 * max(1, rows[l_]["n_tokens"]):
                            continue
                    used.add(l_)
                    fresh.append({"subject": it["subject"], "chosen": rows[w_]["code"], "rejected": rows[l_]["code"],
                                  "kind": "fresh", "round": r, "w": w_, "l": l_})
                    break
        # teacher-vs-worst-student pair (same prompt)
        worst = (fails or list(reversed(valid)) or [None])[0]
        tchs = starters.get(it["subject"], [])
        if worst and tchs:
            tch = rng.choice(tchs)
            n_t = len(tch["code"]) / 3.2                       # rough token count; guard only for valid rejecteds
            if not (rows[worst]["valid"] and n_t > 1.5 * max(1, rows[worst]["n_tokens"])):
                teacher.append({"subject": it["subject"], "chosen": tch["code"], "rejected": rows[worst]["code"],
                                "kind": "teacher", "round": r, "w": f"teacher:{tch['teacher']}", "l": worst})
    return winners, fresh, teacher


def stage_round(st, r):
    rd = WORK / "rounds" / f"round_{r:02d}"
    rd.mkdir(parents=True, exist_ok=True)
    pol = st["policy"]
    prompts = round_prompts(r)
    log(f"round {r}: policy {pol['name']}, {len(prompts)} prompts x {TRIES}")
    jobs = [{"key": f"{it['id']}_t{k}", "subject": it["subject"], "seed": 10 * r + (k % 2), "temperature": ROUND_TEMP}
            for it in prompts for k in range(TRIES)]
    rows = generate(pol["adapter"], jobs, rd / "gen.jsonl", f"gen_round{r:02d}.log")
    rows = assess(rows, rd / "img")
    n_valid = sum(r_["valid"] for r_ in rows.values())
    log(f"round {r}: {n_valid}/{len(rows)} valid paintings")
    groups = [(it["id"], it["subject"], [(f"{it['id']}_t{k}", rows[f"{it['id']}_t{k}"]["png"]) for k in range(TRIES)
                                         if rows[f"{it['id']}_t{k}"]["valid"]]) for it in prompts]
    judged = judge_groups(groups, rd / "judge")
    rng = random.Random(r)
    winners, fresh, teacher = select(rows, judged, prompts, rng, r)
    if JUDGE_B_MISSING:
        decide(f"round {r}: Judge B gave no ranking for {len(JUDGE_B_MISSING)} of {len(prompts)} prompts "
               f"({', '.join(JUDGE_B_MISSING[:6])}...); Judge A-only contingency rule used for those (Judge A avg <= {JUDGE_A_ONLY_BAR}).")
    replay_pool = [p for rr in range(1, r) for p in read_jsonl(WORK / "rounds" / f"round_{rr:02d}" / "pairs_fresh.jsonl")]
    n_side = max(1, round(len(fresh) / 3))                   # 60% fresh / 20% teacher / 20% replay
    rng.shuffle(teacher)
    pairs = fresh + teacher[:n_side] + (rng.sample(replay_pool, min(n_side, len(replay_pool))) if replay_pool else [])
    with open(rd / "pairs_fresh.jsonl", "w", encoding="utf-8") as f:
        f.writelines(json.dumps(p) + "\n" for p in fresh)
    with open(rd / "pairs.jsonl", "w", encoding="utf-8") as f:
        f.writelines(json.dumps(p) + "\n" for p in pairs)
    # RFT data: winners + 1:1 teacher replay (this round's prompts first)
    starters = starter_by_subject()
    rft = [{"subject": rows[k]["subject"], "code": rows[k]["code"], "kind": "winner"} for k in winners]
    tpool = [t for it in prompts for t in starters.get(it["subject"], [])]
    rng.shuffle(tpool)
    rft += [{"subject": t["subject"], "code": t["code"], "kind": "teacher"} for t in tpool[:len(winners)]]
    with open(rd / "rft.jsonl", "w", encoding="utf-8") as f:
        f.writelines(json.dumps(x) + "\n" for x in rft)
    log(f"round {r}: {len(winners)} RFT winners, pairs fresh {len(fresh)} + teacher {min(n_side, len(teacher))} + "
        f"replay {min(n_side, len(replay_pool))}")
    (rd / "summary.json").write_text(json.dumps({"valid": n_valid, "n": len(rows), "winners": len(winners),
                                                "pairs": len(pairs), "fresh": len(fresh)}), encoding="utf-8")

    methods = ["rpo", "rft"] if st.get("method") is None else [st["method"]]
    cands = {}
    for m in methods:
        out = WORK / "checkpoints" / f"round_{r:02d}_{m}"
        if m == "rpo":
            if len(pairs) < 8:
                log(f"round {r}: only {len(pairs)} pairs, skipping rpo")
                continue
            sh(["train.py", "rpo", "--data", rd / "pairs.jsonl", "--out", out, "--init", pol["adapter"], "--model", MODEL, *RPO_ARGS],
               WORK / "logs" / f"train_round{r:02d}_rpo.log")
        else:
            if len(rft) < 8:
                log(f"round {r}: only {len(rft)} RFT rows, skipping rft")
                continue
            sh(["train.py", "sft", "--data", rd / "rft.jsonl", "--out", out, "--init", pol["adapter"], "--model", MODEL, *RFT_ARGS],
               WORK / "logs" / f"train_round{r:02d}_rft.log")
        name = f"r{r}_{m}"
        _, stats = eval_ckpt(name, out)
        cands[name] = {"name": name, "adapter": str(out), "stats": stats, "method": m}
    if not cands:
        decide(f"round {r}: no candidate trained; policy stays {pol['name']}")
        return
    names = [pol["name"], *cands]
    judges = ("judge_a", "judge_a", "judge_b", "audit") if len(cands) > 1 else ("judge_a", "judge_a", "judge_b")
    w = compare(names, tag=f"round{r:02d}", judges=judges)
    best, best_w = None, -1
    for n, c in cands.items():
        wr = w[f"consensus:{n}>{pol['name']}"]
        c["win_vs_policy"] = wr
        if wr is not None and wr > best_w:
            best, best_w = n, wr
    if len(cands) > 1:
        a, b = list(cands)
        ab = w[f"consensus:{a}>{b}"]
        msg = (f"round {r} ablation: {a} vs policy {cands[a]['win_vs_policy']}, {b} vs policy {cands[b]['win_vs_policy']},"
               f" {a} over {b} = {ab}; audit judge {a}>{b} = {w.get(f'audit:{a}>{b}')}.")
        if ab is not None and abs(ab - 0.5) <= 0.06:
            best = next(n for n in cands if cands[n]["method"] == "rpo")
            msg += " Within +-6%: prefer RPO."
        else:
            best = a if (ab is None or ab >= 0.5) else b
        st["method"] = cands[best]["method"]
        decide(msg + f" Method for later rounds: {st['method']}.")
    c = cands[best]
    pstats = st.get("stats", {}).get(pol["name"], {})
    reasons = []
    if c["win_vs_policy"] is None or c["win_vs_policy"] < 0.5:
        reasons.append(f"dev win rate vs policy {c['win_vs_policy']} < 0.5")
    if c["stats"]["dev_valid"] < 0.9 * pstats.get("dev_valid", 0):
        reasons.append(f"valid rate fell {pstats.get('dev_valid')} -> {c['stats']['dev_valid']}")
    if c["stats"]["dev_median_tokens"] > 2800:
        reasons.append(f"median length {c['stats']['dev_median_tokens']} > 2800")
    st["stats"] = st.get("stats", {}) | {c["name"]: c["stats"]}
    if reasons:
        decide(f"round {r}: ROLLBACK {c['name']} ({'; '.join(reasons)}); policy stays {pol['name']}.")
    else:
        st["policy"] = {"name": c["name"], "adapter": c["adapter"]}
        st["accepted"].append(st["policy"])
        decide(f"round {r}: accept {c['name']} (dev win rate vs {pol['name']} = {c['win_vs_policy']}).")
    publish(st)


def round_outcomes(st):
    """[{round, accepted, reason}] for every finished round, from the LAST outcome decision logged for that round
    (a round that was re-run after an incident keeps only its final outcome)."""
    text = (WORK / "logs" / "night.log").read_text(encoding="utf-8") if (WORK / "logs" / "night.log").exists() else ""
    out = []
    for r in sorted(int(d[5:]) for d in st["done"] if d.startswith("round") and d[5:].isdigit()):
        hits = re.findall(rf"DECISION: round {r}: ((?:accept|ROLLBACK|no candidate trained).*)", text)
        last = hits[-1] if hits else ""
        out.append({"round": r, "accepted": last.startswith("accept"), "reason": last.strip()})
    return out


def publish(st):
    """Copy test paintings (seed 0 = first try, no picking) of every accepted checkpoint to <run>/run_assets/."""
    labels = {"base": "before training"}
    chain = [{"name": "base"}] + st["accepted"]
    RUN_ASSETS.mkdir(parents=True, exist_ok=True)
    cks, all_rows = [], {}
    for i, c in enumerate(chain):
        n = c["name"]
        if c.get("label"):
            lab = c["label"]
        elif n.startswith("sft"):
            lab = "after example paintings"
        elif n.startswith("r"):
            lab = f"after practice round {n.split('_')[0][1:]} (AI judges)"
        else:
            lab = labels.get(n, n)
        rows = json.loads((WORK / "eval" / n / "assessed.json").read_text(encoding="utf-8"))
        all_rows[n] = rows
        (RUN_ASSETS / n).mkdir(exist_ok=True)
        for k, r in rows.items():            # only real paintings are copied; a failed try stays null in the manifest
            if k.startswith("test") and r.get("valid") and r.get("png") and Path(r["png"]).exists():
                shutil.copyfile(r["png"], RUN_ASSETS / n / f"{k}.png")
        cks.append({"id": n, "label": lab, "order": i, "valid_rate_test": st.get("stats", {}).get(n, {}).get("test_valid"),
                    **c.get("extra", {})})
    flowers = []
    for it in load_split("test"):
        imgs, status = {}, {}
        for c in cks:
            r = all_rows[c["id"]].get(f"{it['id']}_s0", {})
            ok = bool(r.get("valid")) and (RUN_ASSETS / c["id"] / f"{it['id']}_s0.png").exists()
            imgs[c["id"]] = f"{c['id']}/{it['id']}_s0.png" if ok else None
            status[c["id"]] = "ok" if ok else (r.get("why") or "failed")
        flowers.append({"id": it["id"], "subject": it["subject"], "images": imgs, "status": status})
    man = {"updated": datetime.now().isoformat(timespec="minutes"), "checkpoints": cks, "flowers": flowers,
           "images_are": "first try (seed 0), not picked", "win_judge": "ai", "tries_per_flower": TRIES,
           "complete": bool(st.get("complete")), "rounds": (ro := round_outcomes(st)), "rounds_tried": len(ro),
           "rounds_accepted": sum(x["accepted"] for x in ro),
           "note": "Held-out flowers the model never trained on. First try per flower (seed 0), no picking. A null "
                   "image means that try failed; flowers[].status says why (code rejected, crash, blank or tiny, or "
                   "truncated = ran past the length limit)."}
    old = RUN_ASSETS / "manifest.json"
    if old.exists():                      # keep fields added later (final curve, people's round) across republishes
        prev = json.loads(old.read_text(encoding="utf-8"))
        for k in ("winrate_over_base", "winrate_over_examples", "people"):
            if k in prev:
                man[k] = prev[k]
    (RUN_ASSETS / "manifest.json").write_text(json.dumps(man, indent=1), encoding="utf-8")
    log(f"published {len(cks)} checkpoints to {RUN_ASSETS}")


def stage_final(st):
    """Held-out TEST set, first try (seed 0): every accepted checkpoint and the base ranked together per flower by
    Judge A x2 + Judge B, plus Audit as the unseen audit judge. Win rate of each checkpoint over the base."""
    chain = ["base"] + [c["name"] for c in st["accepted"]]
    if len(chain) > 8:
        chain = chain[:2] + chain[-6:]
    w = compare(chain, split="test", judges=("judge_a", "judge_a", "judge_b", "audit"), tag="final", seeds=[1000])
    curve = [{"checkpoint": n, "consensus_over_base": w.get(f"consensus:{n}>base"),
              "consensus_wins": w.get(f"n:consensus:{n}>base", [None, None])[0],
              "n": w.get(f"n:consensus:{n}>base", [None, None])[1],
              "audit_over_base": w.get(f"audit:{n}>base"),
              "audit_wins": w.get(f"n:audit:{n}>base", [None, None])[0],
              "audit_n": w.get(f"n:audit:{n}>base", [None, None])[1],
              "counting": "one comparison per held-out flower and pair of checkpoints (first try each); a failed try "
                          "loses to a painting; a tie counts as half a win; two failed tries are not counted"}
             for n in chain[1:]]
    # the honest question for the practice rounds: better than the examples-only (SFT) stage? Same judging pass.
    ex = st["accepted"][0]["name"] if st["accepted"] else None
    over_ex = []
    for n in chain[1:]:
        if ex is None or n == ex or chain.index(n) < chain.index(ex):
            continue
        c, cl = w.get(f"n:consensus:{n}>{ex}", [None, None]), w.get(f"n:audit:{n}>{ex}", [None, None])
        over_ex.append({"checkpoint": n, "versus": ex, "consensus_over_examples": w.get(f"consensus:{n}>{ex}"),
                        "consensus_wins": c[0], "n": c[1], "audit_over_examples": w.get(f"audit:{n}>{ex}"),
                        "audit_wins": cl[0], "audit_n": cl[1]})
    (WORK / "eval" / "final_curve.json").write_text(json.dumps({"over_base": curve, "over_examples": over_ex}, indent=1),
                                                    encoding="utf-8")
    decide("final test curve (held-out flowers, first try): over base " + json.dumps(curve) + "; over the examples-only "
           "stage " + json.dumps(over_ex))
    man = json.loads((RUN_ASSETS / "manifest.json").read_text(encoding="utf-8"))
    man["winrate_over_base"] = curve
    man["winrate_over_examples"] = over_ex
    (RUN_ASSETS / "manifest.json").write_text(json.dumps(man, indent=1), encoding="utf-8")


# ---------------------------------------------------------------------------------------------------- main
def main():
    (WORK / "logs").mkdir(parents=True, exist_ok=True)
    st = state()
    for stage, fn in (("base_eval", stage_base_eval), ("sft", stage_sft), ("sft_eval", stage_sft_eval)):
        if stage not in st["done"]:
            log(f"=== stage {stage}")
            fn(st)
            st["done"].append(stage)
            save(st)
            if stage == "sft_eval":
                publish(st)
    r = 1 + sum(1 for d in st["done"] if d.startswith("round"))
    while r <= MAX_ROUNDS:
        est = st.get("last_round_s", 3600 if r == 1 else 2700)
        if past_deadline(1.05 * est):
            log(f"next round would take ~{est / 60:.0f} min and end after {DEADLINE}; stopping rounds")
            break
        log(f"=== round {r}")
        t0 = time.time()
        stage_round(st, r)
        st["done"].append(f"round{r}")
        st["last_round_s"] = time.time() - t0 if r > 1 else 0.8 * (time.time() - t0)   # round 1 trains two methods
        save(st)
        r += 1
    log("deadline reached; final")
    publish(st)
    if "final" not in st["done"]:
        stage_final(st)
        st["done"].append("final")
        st["complete"] = True                   # the deck reads manifest.complete: no more AI-judged stages tonight
        save(st)
        publish(st)
    if "people_pool" not in st["done"]:          # ready for the morning round where people make the picks
        import people_round
        people_round.stage_pool(st)
        st["done"].append("people_pool")
        save(st)
    log("night done")


if __name__ == "__main__":
    main()
