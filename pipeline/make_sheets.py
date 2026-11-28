"""Progress sheet from <run>/run_assets/manifest.json: rows = the 16 held-out test flowers, columns = checkpoints in
training order, first try (seed 0) only, no picking. A grey cell = that try failed; it names the reason (manifest
flowers[].status: code rejected, crash, blank or tiny, truncated = ran past the length limit).

    python make_sheets.py            -> night/sheets/progress.png
"""
import json, textwrap
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.patches import Rectangle  # noqa: E402

from common import NIGHT  # noqa: E402

RUN = NIGHT / "run_assets"
INK, ACCENT, BG, MUTED = "#111111", "#3348FF", "#F7F5F0", "#8A8A86"


def main():
    man = json.loads((RUN / "manifest.json").read_text(encoding="utf-8"))
    cks, flowers = man["checkpoints"], man["flowers"]
    nc, nr = len(cks), len(flowers)
    cell = 1.25
    fig = plt.figure(figsize=(2.2 + nc * cell, 1.4 + nr * cell), dpi=110, facecolor=BG)
    W, H = fig.get_size_inches()
    for ci, c in enumerate(cks):
        fig.text((2.0 + ci * cell + cell / 2) / W, 1 - 0.55 / H, textwrap.fill(c["label"], 16), ha="center",
                 va="center", fontsize=7.5, color=ACCENT if ci == nc - 1 else INK, linespacing=1.1)
    for ri, f in enumerate(flowers):
        y = 1 - (0.9 + (ri + 1) * cell) / H
        fig.text(1.9 / W, y + cell / 2 / H, f["subject"].replace("a ", "", 1).replace("an ", "", 1), ha="right",
                 va="center", fontsize=9, color=MUTED)
        for ci, c in enumerate(cks):
            ax = fig.add_axes([(2.0 + ci * cell) / W, y, (cell - 0.05) / W, (cell - 0.05) / H])
            ax.set_xticks([]); ax.set_yticks([])
            for sp in ax.spines.values():
                sp.set_color("#D6D2C6")
            rel = f["images"].get(c["id"])
            if rel and (RUN / rel).exists():
                ax.imshow(plt.imread(RUN / rel))
            else:
                ax.set_xlim(0, 1); ax.set_ylim(0, 1)
                ax.add_patch(Rectangle((0, 0), 1, 1, color="#DDDAD2"))
                why = (f.get("status", {}).get(c["id"]) or "failed").split(":")[0].split(" (")[0]
                label = "failed\n" + why if why not in ("failed", "ok") else "failed"
                ax.text(0.5, 0.5, label, ha="center", va="center", fontsize=6.5, color=MUTED)
    fig.text(0.01, 0.005, "Held-out flowers (never trained on) · first try each, no picking · " + man["updated"],
             fontsize=8, color=MUTED)
    out = NIGHT / "sheets" / "progress.png"
    out.parent.mkdir(exist_ok=True)
    fig.savefig(out, facecolor=BG)
    print(out)


if __name__ == "__main__":
    main()
