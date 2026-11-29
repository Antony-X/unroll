"""AI judges that RANK a group of paintings of the same flower (listwise), never score them absolutely.

Judge slots: "judge_a" is called twice (two independent random orders), "judge_b" once; "audit" is an unseen audit
judge (never used to pick training data). Each call sees the paintings in a fresh seeded random order, labelled
P1..PN, and returns a full ranking plus a yes/no "shows the named flower" per painting.

Each slot is a command you configure (our run used vision-language models through their command-line tools):

    UNROLL_JUDGE_A="my-judge --model x"   UNROLL_JUDGE_B="..."   UNROLL_JUDGE_AUDIT="..."

The command gets the rubric on stdin and the labelled JPEG paths (P1.jpg, P2.jpg, ...) as trailing arguments, and must
print the judge's reply (JSON as in RUBRIC). In the product, rankings come from people's taps (see tap_server.py and
people_round.py); AI judges stand in when no crowd is online.

    from judge import rank_group
    r = rank_group(subject, [png paths], judges=("judge_a", "judge_a", "judge_b"), seed=..., workdir=...)
    r["ranks"][judge_i] = {original index: rank 1..N}, r["flower_ok"][judge_i] = {index: bool}
"""
import json, os, random, re, shlex, subprocess, time
from pathlib import Path


RUBRIC = """You are judging watercolour paintings of {subject}. Each one was painted by a computer program, but judge
only what you SEE. Rank ALL {n} paintings from best (first) to worst (last). Criteria, in this order:
1. It clearly shows {subject}: the right flower shape and colour, recognisable at a glance. A blank page, a tiny scrap,
   a smudge or an abstract blob is worse than any real flower.
2. It is a beautiful loose watercolour: layered translucent washes, soft bleeding edges, depth, a pleasing composition
   that uses the page well (not tiny in a corner, not cut off).
3. Overall appeal: which would a person most like to hang on their wall?
Do not reward sheer size, darkness or amount of paint for its own sake. No ties.
Reply with JSON only, no other text:
{{"ranking": ["P3", "P1", ...all {n} labels...], "flower_ok": {{"P1": true, "P2": false, ...}}}}"""


def _jpeg(src, dst, size=512):
    from PIL import Image
    Image.open(src).convert("RGB").resize((size, size), Image.LANCZOS).save(dst, quality=88)


def _parse(text, n):
    m = re.search(r"\{.*\}", text or "", re.S)
    if not m:
        return None
    try:
        d = json.loads(m.group(0))
    except json.JSONDecodeError:
        return None
    labels = {f"P{i + 1}" for i in range(n)}
    if not isinstance(d, dict):
        return None
    ranking, ok = d.get("ranking"), d.get("flower_ok")
    if not isinstance(ranking, list) or not all(isinstance(x, str) for x in ranking):
        return None
    if len(ranking) != n or set(ranking) != labels:
        return None
    if not isinstance(ok, dict) or set(ok) != labels or any(type(v) is not bool for v in ok.values()):
        return None
    return ranking, ok


def complete_ballots(raw, judges, n):
    """Require every scheduled ballot, including repeated orders and any requested audit."""
    if not isinstance(raw, dict) or raw.get("judges") != list(judges):
        return False
    ranks, flags = raw.get("ranks"), raw.get("flower_ok")
    if not all(isinstance(x, list) and len(x) == len(judges) for x in (ranks, flags)):
        return False
    ids = {str(i) for i in range(n)}
    for rank, flag in zip(ranks, flags):
        if not isinstance(rank, dict) or not isinstance(flag, dict):
            return False
        if set(map(str, rank)) != ids or set(map(str, flag)) != ids:
            return False
        if any(type(v) is not int for v in rank.values()) or set(rank.values()) != set(range(1, n + 1)):
            return False
        if any(type(v) is not bool for v in flag.values()):
            return False
    return True



def _ask_command(slot, prompt, images, timeout=600):
    """Run the command configured for this judge slot (env UNROLL_JUDGE_A / _B / _AUDIT) and return its output."""
    var = "UNROLL_JUDGE_" + slot.upper().replace("JUDGE_", "")
    cmd = os.environ.get(var)
    if not cmd:
        raise RuntimeError(f"no judge configured: set {var} to a command (see the top of judge.py)")
    r = subprocess.run(shlex.split(cmd, posix=os.name != "nt") + [str(im) for im in images], input=prompt,
                       capture_output=True, text=True, encoding="utf-8", timeout=timeout)
    r.check_returncode()
    return r.stdout


def judge_once(judge, subject, pngs, seed, workdir, tries=3):
    """One judge call (with retries) on a fresh random order. Returns ({idx: rank}, {idx: flower_ok}) or None."""
    n = len(pngs)
    order = list(range(n))
    random.Random(seed).shuffle(order)                      # order[k] = original index shown as P{k+1}
    labels = [f"P{k + 1}" for k in range(n)]
    call_dir = Path(workdir) / f"{judge}_{seed}"
    call_dir.mkdir(parents=True, exist_ok=True)
    imgs = []
    for k, i in enumerate(order):
        dst = call_dir / f"P{k + 1}.jpg"
        _jpeg(pngs[i], dst)
        imgs.append(dst)
    prompt = RUBRIC.format(subject=subject, n=n)
    for t in range(tries):
        try:
            if judge not in ("judge_a", "judge_b", "audit"):
                raise ValueError(judge)
            text = _ask_command(judge, prompt + "\nThe attached images are, in order: " + ", ".join(labels) + ".", imgs)
        except Exception as e:  # noqa: BLE001
            text = f"error {e!r}"
        (call_dir / f"reply_{t}.txt").write_text(text or "", encoding="utf-8")
        parsed = _parse(text, n)
        if parsed:
            rk, ok = parsed
            ranks = {order[int(l[1:]) - 1]: pos + 1 for pos, l in enumerate(rk)}
            flower = {order[int(l[1:]) - 1]: v for l, v in ok.items()}
            return ranks, flower
        time.sleep(2 * (t + 1))
    return None


def rank_group(subject, pngs, judges=("judge_a", "judge_a", "judge_b"), seed=0, workdir="."):
    """Calls the judges one after another for this group (groups run in parallel from the caller).
    Returns {"judges": [...], "ranks": [dict|None], "flower_ok": [dict|None]}."""
    res = {"judges": list(judges), "ranks": [], "flower_ok": []}
    for j, judge in enumerate(judges):
        r = judge_once(judge, subject, pngs, seed * 1000 + j, workdir)
        res["ranks"].append(r[0] if r else None)
        res["flower_ok"].append(r[1] if r else None)
    return res


def consensus(res, n):
    """: consensus = 0.5 * mean(Judge A ranks) + 0.5 * Judge B rank (lower is better). Falls back to whatever
    judges answered. Returns {idx: {"judge_a": avg or None, "judge_b": rank or None, "score": consensus, "flower": bool}}."""
    out = {}
    for i in range(n):
        cx = [r[i] for jn, r in zip(res["judges"], res["ranks"]) if jn == "judge_a" and r]
        nx = [r[i] for jn, r in zip(res["judges"], res["ranks"]) if jn == "judge_b" and r]
        c = sum(cx) / len(cx) if cx else None
        ne = sum(nx) / len(nx) if nx else None
        parts = [x for x in (c, ne) if x is not None]
        fl = [f[i] for f in res["flower_ok"] if f]
        out[i] = {"judge_a": c, "judge_b": ne, "score": sum(parts) / len(parts) if parts else None,
                  "flower": (sum(fl) > len(fl) / 2) if fl else None}
    return out
