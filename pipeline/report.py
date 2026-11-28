"""Numbers of the overnight run, read from the run's own files (nothing typed by hand). Writes <run>/REPORT_numbers.md.

    python pipeline/report.py          (from the repository root; <run> is run/ unless UNROLL_RUN_DIR says otherwise)
Tables: (1) every evaluated checkpoint: valid paintings on dev/test with raw counts, median length;
(2) every practice round: paintings, winners, pairs, the keep-or-roll-back decision (from logs/night.log);
(3) every head-to-head comparison, per judge, with raw counts; (4) the final curve on test, if the final stage ran;
(5) the people's round, if it ran (state.json, the night log, rounds/people/summary.json and its comparison files).
"""
import json, re

from common import NIGHT

EVAL, ROUNDS = NIGHT / "eval", NIGHT / "rounds"


# training order (the run sorted by file time; a git checkout does not keep file times)
ORDER = ["base", "sft_e2", "sft_e3", "r1_rpo", "r1_rft", "r2_rft", "r3_rft", "r4_rft", "r5_rft", "people",
         "compare_dev_sft", "compare_dev_round01", "compare_dev_round02", "compare_dev_round03", "compare_dev_round04",
         "compare_dev_round05", "compare_test_final", "compare_dev_people", "compare_test_people_final"]


def _stage_order(p):
    return (ORDER.index(p.stem) if p.stem in ORDER else len(ORDER), p.name)


def frac(w, t):
    return f"{w:g}/{t:g} ({w / t:.2f})" if t else "n/a"


def night_log():
    f = NIGHT / "logs" / "night.log"
    return f.read_text(encoding="utf-8") if f.exists() else ""


def checkpoints():
    out = ["| checkpoint | dev valid | test valid | dev median tokens |", "|---|---|---|---|"]
    for d in sorted(EVAL.iterdir(), key=_stage_order):
        f = d / "assessed.json"
        if not f.exists():
            continue
        rows = json.loads(f.read_text(encoding="utf-8"))
        dev = [r for k, r in rows.items() if k.startswith("dev")]
        test = [r for k, r in rows.items() if k.startswith("test")]
        med = sorted(r["n_tokens"] for r in dev)[len(dev) // 2] if dev else None
        out.append(f"| {d.name} | {frac(sum(r['valid'] for r in dev), len(dev))} | "
                   f"{frac(sum(r['valid'] for r in test), len(test))} | {med} |")
    return out


def rounds():
    log = night_log()
    out = ["The gate after each round (pipeline/night.py): keep the new checkpoint only if the AI judges prefer it in at "
           "least half of the dev comparisons against the current one (16 dev flowers x 2 tries x 2 tries = 64; a tie "
           "counts half), keeps at least 90% of the current one's dev valid rate, and has a median length of at most 2800 "
           "tokens.", "",
           "| round | valid paintings | RFT winners | pairs (fresh) | decision (last logged) |", "|---|---|---|---|---|"]
    for d in sorted(ROUNDS.glob("round_*")):
        s = d / "summary.json"
        if not s.exists():
            continue
        x = json.loads(s.read_text(encoding="utf-8"))
        r = int(d.name.split("_")[1])
        ds = re.findall(rf"DECISION: (round {r}[: ].*)", log)
        out.append(f"| {r} | {frac(x['valid'], x['n'])} | {x['winners']} | {x['pairs']} ({x['fresh']}) | "
                   f"{(ds[-1] if ds else '').replace('|', '/')} |")
    return out


def judge_answers():
    """{compare file stem: {judge slot: [flowers it ranked, flowers]}} from eval/judge_answers.json, if the run has it."""
    f = EVAL / "judge_answers.json"
    return json.loads(f.read_text(encoding="utf-8"))["files"] if f.exists() else {}


def comparisons():
    out = ["Each file ranks the named checkpoints' paintings of a flower together. The consensus is 0.5 x mean(judge A's "
           "two rankings) + 0.5 x judge B's ranking, or judge A alone where judge B gave none. \"no answer\" marks a judge "
           "slot that ranked none of the flowers in that file (eval/judge_answers.json): compare() counts each of its "
           "comparisons as a tie, so its raw count would read exactly half. Judge B stopped answering after round 1. "
           "The archive names the judge slots, not the models behind them.", ""]
    answers = judge_answers()
    for f in sorted(EVAL.glob("compare_*.json"), key=_stage_order):
        if "judge_a_only" in f.name:
            continue
        w = json.loads(f.read_text(encoding="utf-8"))
        split = "held-out test flowers, first try" if "_test_" in f.name else "dev flowers, two tries each"
        judges = sorted({k.split(":")[0] for k in w if not k.startswith("n:")})
        silent = {j for j, (ranked, _) in answers.get(f.stem, {}).items() if ranked == 0}
        out += [f"**{f.stem}** ({split}; wins / comparisons; a tie counts 0.5)", "",
                "| pair | " + " | ".join(judges) + " |", "|---|" + "---|" * len(judges)]
        pairs = sorted({k.split(":", 1)[1] for k in w if k.startswith("consensus:")})
        for p in pairs:
            a, b = p.split(">")
            if a == "base":                       # show "X over base", not the mirror
                continue
            cells = ["no answer" if j in silent else frac(*w[f"n:{j}:{p}"]) if w.get(f"n:{j}:{p}") else "n/a"
                     for j in judges]
            out.append(f"| {a} over {b} | " + " | ".join(cells) + " |")
        out.append("")
    return out


def final_curve():
    f = EVAL / "final_curve.json"
    if not f.exists():
        return ["(final stage has not run yet)"]
    c = json.loads(f.read_text(encoding="utf-8"))
    out = []
    for key in ("over_base", "over_examples"):
        vs = "base" if key == "over_base" else "the examples-only stage"
        out += [f"**{key}**: held-out test, first try, wins over {vs} (a tie counts 0.5)", "",
                "| checkpoint | consensus (AI judges) | Audit judge (never used for picks) |", "|---|---|---|"]
        for e in c.get(key, []):
            cw = frac(e["consensus_wins"], e["n"]) if e.get("n") else "n/a"
            cl = frac(e["audit_wins"], e["audit_n"]) if e.get("audit_n") else "n/a"
            out.append(f"| {e['checkpoint']} | {cw} | {cl} |")
        out.append("")
    return out


def blind_flowers(a, b):
    """(flowers, dev flowers): the dev flowers whose first try is valid for both checkpoints. These are the flowers of
    the blind picks (the same rule as pipeline/tap_server.py --mode dev)."""
    rows = [json.loads((EVAL / ck / "assessed.json").read_text(encoding="utf-8")) for ck in (a, b)]
    keys = [k for k in rows[0] if k.startswith("dev") and k.endswith("_s0")]
    return sum(bool(rows[0][k].get("valid") and rows[1].get(k, {}).get("valid")) for k in keys), len(keys)


def people():
    st = json.loads((NIGHT / "state.json").read_text(encoding="utf-8"))
    lines = re.findall(r"\[(\d\d:\d\d:\d\d)\] DECISION: (people (?:pool|round).*)", night_log())
    sf = ROUNDS / "people" / "summary.json"
    s = json.loads(sf.read_text(encoding="utf-8")) if sf.exists() else None
    if not lines and s is None:
        return ["(the people's round has not run)"]
    out = []
    acc = next((a for a in st.get("accepted", []) if a["name"] == "people"), None)
    if s is not None:
        bd = s["blind_dev"]
        prev = next((k[len("people_over_"):] for k in s.get("test_ai", {})
                     if k.startswith("people_over_") and not k.endswith("_counts")
                     and k not in ("people_over_base", "people_over_examples")), None)
        pa = s["person_ai_agreement"]
        where = "the dev flowers"
        if prev and (EVAL / prev / "assessed.json").exists() and (EVAL / "people" / "assessed.json").exists():
            n, of = blind_flowers(prev, "people")
            where = f"{n} of the {of} dev flowers, those with a valid first try from both models"
        rows = [
            ("taps used for training", f"{s['taps']} by {s['people']} {'person' if s['people'] == 1 else 'people'} "
                                       f"({s['pairs']} distinct pairs)"),
            ("training data", f"{s['trained_on']} paintings, the people's favourite of each flower "
                              f"(method {s['method']}: fine-tuned on them)"),
            ("AI judges agree with the people's pick", frac(pa["agree"], pa["n"]) + " of the pairs they ranked apart"),
            ("gate 1, safety (dev valid rate drops by at most 2 of 32; AI judges' dev win rate >= 0.375)",
             f"passed; AI dev win rate over the previous model {s['ai_dev_winrate_vs_previous']}" if not s["safety"]
             else "failed: " + "; ".join(s["safety"])),
            (f"gate 2, blind picks on {where} (keep at >= 0.5 of at least 8 picks)",
             f"{bd['people_wins']} of {bd['votes']} for the new model ({bd['skips']} skip"
             f"{'' if bd['skips'] == 1 else 's'}) by {bd['raters']} rater{'' if bd['raters'] == 1 else 's'}"),
            ("decision", "accepted" if s["accepted"] else "rejected"),
        ]
        t = s.get("test_ai", {})
        ans = judge_answers().get("compare_test_people_final", {})
        who = ", ".join(sorted(j for j, (ranked, _) in ans.items() if ranked)) or "AI judges"
        for key, label in ((f"people_over_{prev}", f"over the previous model ({prev})"), ("people_over_base", "over base"),
                           ("people_over_examples", "over the examples-only stage")):
            if t.get(key + "_counts"):
                rows.append((f"held-out test flowers, first try, {who}: {label}", frac(*t[key + "_counts"])))
        out += ["From `rounds/people/summary.json` (the gate's own record, written by pipeline/people_round.py):", "",
                "| | |", "|---|---|", *[f"| {k} | {v} |" for k, v in rows], ""]
    elif acc is not None:
        ex = acc.get("extra", {})
        out += [f"Accepted after {ex.get('taps')} taps by {ex.get('people')} people (state.json).", ""]
    if lines:
        out += ["The people's round in the night log:", "", *[f"- `{t}` {m}" for t, m in lines], ""]
    return out


def main():
    st = json.loads((NIGHT / "state.json").read_text(encoding="utf-8"))
    parts = ["# Overnight run: numbers", "", f"Generated by pipeline/report.py from the run files. Accepted chain: "
             f"{' -> '.join(['base'] + [a['name'] for a in st['accepted']])}; method after round 1: {st.get('method')}.",
             "dev and test = 16 held-out flowers x 2 tries each (seed 0 and 1, no picking).", "",
             "## 1. Valid paintings per checkpoint", "", *checkpoints(), "",
             "## 2. Practice rounds", "", *rounds(), "",
             "## 3. Head-to-head comparisons", "", *comparisons(),
             "## 4. Final curve on test", "", *final_curve(), "## 5. People's round", "", *people()]
    out = NIGHT / "REPORT_numbers.md"
    out.write_text("\n".join(parts), encoding="utf-8")
    print(out)


if __name__ == "__main__":
    main()
