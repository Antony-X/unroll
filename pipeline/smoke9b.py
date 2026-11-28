"""9B pre-flight: load time + VRAM, generation throughput at several batch sizes, and
one SFT training step at the LONGEST teacher sequence with peak VRAM. Results -> logs/speed.md (appended by hand).

    python smoke9b.py gen      # generation throughput
    python smoke9b.py train    # one LoRA step at max length (separate process: clean VRAM)
"""
import json, sys, time
from pathlib import Path

import torch

from common import NIGHT


def gen():
    from student import load, paint
    t = time.time()
    model, tok = load("9b")
    print(f"load {time.time() - t:.0f}s, VRAM {torch.cuda.memory_allocated() / 2**30:.1f} GB", flush=True)
    subs = ["a pink cosmos", "an orange zinnia", "a red anemone", "a peach ranunculus"]
    for bs in (16, 32, 48):
        torch.cuda.reset_peak_memory_stats()
        t = time.time()
        rows = paint(model, tok, (subs * 16)[:bs], n_per=1, batch_size=bs, max_new=1536, log=False)
        dt = time.time() - t
        ntok = sum(r["n_tokens"] for r in rows)
        print(f"batch {bs}: {ntok} tokens in {dt:.0f}s = {ntok / dt:.0f} tok/s, finished {sum(r['finished'] for r in rows)}"
              f"/{bs}, peak VRAM {torch.cuda.max_memory_allocated() / 2**30:.1f} GB", flush=True)
    (NIGHT / "logs" / "smoke" / "gen9b_sample.js").write_text(rows[0]["code"], encoding="utf-8")


def train():
    import train as T
    rows = [json.loads(l) for l in (NIGHT / "data" / "sft_starter.jsonl").read_text(encoding="utf-8").splitlines()]
    class A:  # minimal args for make_model
        model, init, rank, alpha, dropout = "9b", None, 32, 64, 0.05
    model, tok = T.make_model(A)
    enc = [e for e in (T.encode(tok, r["subject"], r["code"], 4608) for r in rows) if e is not None]
    ids, plen = max(enc, key=lambda e: len(e[0]))
    print("longest sequence", len(ids), "tokens", flush=True)
    opt = torch.optim.AdamW([p for p in model.parameters() if p.requires_grad], lr=1e-5, fused=True)
    for i in range(3):
        torch.cuda.reset_peak_memory_stats()
        t = time.time()
        lp = T.completion_logps(model, ids, plen)
        (-lp.mean()).backward()
        opt.step(); opt.zero_grad(set_to_none=True)
        torch.cuda.synchronize()
        print(f"step {i}: {time.time() - t:.1f}s, loss {-lp.mean().item():.3f}, peak VRAM "
              f"{torch.cuda.max_memory_allocated() / 2**30:.1f} GB", flush=True)


if __name__ == "__main__":
    {"gen": gen, "train": train}[sys.argv[1]]()
