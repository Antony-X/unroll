"""A picture of one practice round: for some flowers, all tries of the model in the order the judges ranked them
(best first); failed tries (no painting) are grey at the end; the ones that became training examples are marked.

    python round_sheet.py 1 [--flowers 6]      -> night/sheets/round_01_ranked.png
    python round_sheet.py people               -> ranked by the AI judges too (for comparison with people's taps)
"""
import argparse, json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.patches import Rectangle  # noqa: E402

from common import NIGHT  # noqa: E402

INK, ACCENT, BG, MUTED, GOOD = "#111111", "#3348FF", "#F7F5F0", "#8A8A86", "#1F9D55"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("round")
    ap.add_argument("--flowers", type=int, default=6)
    a = ap.parse_args()
    name = a.round if not a.round.isdigit() else f"round_{int(a.round):02d}"
    rd = NIGHT / "rounds" / name
    rows = {r["key"]: r for r in map(json.loads, (rd / "gen.jsonl").read_text(encoding="utf-8").splitlines())}
    meta = {k: json.loads((rd / "img" / f"{k}.render.json").read_text(encoding="utf-8")) for k in rows
            if (rd / "img" / f"{k}.render.json").exists()}
    picked = set()
    if (rd / "pairs.jsonl").exists():
        picked |= {json.loads(l)["w"] for l in (rd / "pairs.jsonl").read_text(encoding="utf-8").splitlines()}
    if (rd / "rft.jsonl").exists():
        codes = {json.loads(l)["code"] for l in (rd / "rft.jsonl").read_text(encoding="utf-8").splitlines()}
        picked |= {k for k, r in rows.items() if r["code"] in codes}
    groups = {}
    for p in sorted((rd / "judge").glob("*/result.json")):
        groups[p.parent.name] = json.loads(p.read_text(encoding="utf-8"))
    # flowers with the most valid tries make the clearest picture
    gids = sorted(groups, key=lambda g: -len(groups[g]["cons"]))[:a.flowers]
    n_try = max(len([k for k in rows if k.startswith(g + "_")]) for g in gids)
    cell = 1.3
    fig = plt.figure(figsize=(2.4 + n_try * cell, 0.9 + len(gids) * cell), dpi=110, facecolor=BG)
    W, H = fig.get_size_inches()
    for ri, g in enumerate(gids):
        cons = groups[g]["cons"]
        keys = [k for k in rows if k.startswith(g + "_")]
        ranked = sorted([k for k in keys if k in cons and cons[k]["score"] is not None], key=lambda k: cons[k]["score"])
        failed = [k for k in keys if k not in ranked]
        y = 1 - (0.6 + (ri + 1) * cell) / H
        subj = rows[keys[0]]["subject"]
        fig.text(2.2 / W, y + cell / 2 / H, subj.replace("a ", "", 1).replace("an ", "", 1), ha="right", va="center",
                 fontsize=9, color=MUTED)
        for ci, k in enumerate(ranked + failed):
            ax = fig.add_axes([(2.3 + ci * cell) / W, y, (cell - 0.06) / W, (cell - 0.06) / H])
            ax.set_xticks([]); ax.set_yticks([])
            good = k in picked
            for sp in ax.spines.values():
                sp.set_color(GOOD if good else "#D6D2C6")
                sp.set_linewidth(2.5 if good else 0.8)
            if k in ranked and meta.get(k, {}).get("png"):
                ax.imshow(plt.imread(meta[k]["png"]))
            else:
                ax.set_xlim(0, 1); ax.set_ylim(0, 1)
                ax.add_patch(Rectangle((0, 0), 1, 1, color="#DDDAD2"))
                ax.text(0.5, 0.5, "no painting", ha="center", va="center", fontsize=6.5, color=MUTED)
    fig.text((2.3 + 0.0) / W, 1 - 0.3 / H, "best", fontsize=9, color=INK)
    fig.text((2.3 + n_try * cell - 0.3) / W, 1 - 0.3 / H, "worst", fontsize=9, color=INK, ha="right")
    fig.text(0.01, 0.01, f"{name}: every try of the model for one flower, ranked by the judges; green = used as a good "
             "example for training", fontsize=8, color=MUTED)
    out = NIGHT / "sheets" / f"{name}_ranked.png"
    fig.savefig(out, facecolor=BG)
    print(out)


if __name__ == "__main__":
    main()
