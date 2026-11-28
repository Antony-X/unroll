"""Generate sketches with the student (one model load per call; run as a subprocess so RAM/VRAM are freed after).

    python gen.py --adapter checkpoints/sft --jobs jobs.json --out out.jsonl [--model 9b] [--batch 28]
jobs.json: list of {"key": str, "subject": str, "seed": int, "temperature": float}. Jobs that share a temperature are
generated together, in EVEN batches of at most --batch sequences (a batch costs as many decoding steps as its longest
sequence, so 32 jobs run as 2 x 16, not 28 + 4). Each batch seeds torch's RNG from its first job's seed and its index,
so a job list is reproducible. Rows are written after every batch (a crash loses at most one batch; re-running resumes).
Writes one JSON row per job: {key, subject, seed, temperature, text, code, n_tokens, finished}.
"""
import argparse, json, math, time
from collections import defaultdict
from pathlib import Path

from student import SAMPLING, generate_texts, load, prompt_text
from common import code_of


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--adapter", default=None)
    ap.add_argument("--jobs", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--model", default="9b")
    ap.add_argument("--batch", type=int, default=28)
    ap.add_argument("--max_new", type=int, default=3600)
    a = ap.parse_args()
    jobs = json.loads(Path(a.jobs).read_text(encoding="utf-8"))
    out = Path(a.out)
    done = set()
    if out.exists():
        done = {json.loads(l)["key"] for l in out.read_text(encoding="utf-8").splitlines() if l.strip()}
    todo = [j for j in jobs if j["key"] not in done]
    print(f"{len(todo)} of {len(jobs)} jobs to generate (adapter={a.adapter})", flush=True)
    if not todo:
        return
    t0 = time.time()
    model, tok = load(a.model, adapter=a.adapter)
    print(f"model loaded in {time.time() - t0:.0f}s", flush=True)
    groups = defaultdict(list)
    for j in todo:
        groups[j.get("temperature", SAMPLING["temperature"])].append(j)
    ntok = 0
    t1 = time.time()
    with open(out, "a", encoding="utf-8") as f:
        for temp, js in sorted(groups.items()):
            js = sorted(js, key=lambda j: (len(j["subject"]), j["seed"], j["key"]))   # similar prompt lengths together
            n_b = math.ceil(len(js) / a.batch)
            size = math.ceil(len(js) / n_b)
            sampling = dict(SAMPLING, temperature=temp)
            for b in range(n_b):
                chunk = js[b * size:(b + 1) * size]
                tb = time.time()
                res = generate_texts(model, tok, [prompt_text(tok, j["subject"]) for j in chunk], batch_size=size,
                                     seed=chunk[0]["seed"] * 1000 + b, max_new=a.max_new, sampling=sampling, log=False)
                nb = 0
                for j, (text, n, fin) in zip(chunk, res):
                    nb += n
                    f.write(json.dumps({"key": j["key"], "subject": j["subject"], "seed": j["seed"], "temperature": temp,
                                        "text": text, "code": code_of(text), "n_tokens": n, "finished": fin}) + "\n")
                f.flush()
                ntok += nb
                dt = time.time() - tb
                print(f"  T={temp} batch {b + 1}/{n_b}: {len(chunk)} seqs, {nb} new tokens, {dt:.0f}s, {nb / dt:.0f} tok/s,"
                      f" finished {sum(r[2] for r in res)}/{len(chunk)}", flush=True)
    dt = time.time() - t1
    print(f"generated {len(todo)} sketches, {ntok} tokens in {dt:.0f}s = {ntok / dt:.0f} tok/s", flush=True)


if __name__ == "__main__":
    main()
