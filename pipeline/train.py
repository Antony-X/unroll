"""LoRA training for the student. Two objectives, one file:

  SFT (completion-only):  python train.py sft --data data.jsonl --out checkpoints/NAME [--init ADAPTER] [--model 9b]
      data rows: {"subject": str, "code": str}
      loss = token-level mean NLL over completion tokens (code + <|im_end|>) of the micro-batches in one optimizer
      step (sum of token losses / number of completion tokens in the accumulation group).
  RPO (DPO + NLL):        python train.py rpo --data pairs.jsonl --out checkpoints/NAME --init ADAPTER
      rows: {"subject", "chosen", "rejected"}; reference = the --init adapter, frozen, log-probs precomputed once.
      loss = -logsigmoid(beta * ((pi_c - ref_c) - (pi_r - ref_r))) + alpha * NLL_mean_per_token(chosen)
      where pi_x / ref_x = SUM of completion-token log-probs (standard DPO), NLL is per-token mean on the chosen.

The training text is EXACTLY the inference prompt (student.prompt_text: chat template, thinking off) followed by the
code and <|im_end|>; prompt and completion are tokenised separately and concatenated so the prompt tokens are identical
to the ones generation sees. Hyper-parameters are CLI flags and are written to <out>/train_config.json.
"""
import argparse, json, math, random, time
from pathlib import Path

import torch
import torch.nn.functional as F
from torch.utils.checkpoint import checkpoint

from student import LORA_TARGETS, load, prompt_text


def encode(tok, subject, code, max_len):
    p = tok(prompt_text(tok, subject), add_special_tokens=False).input_ids
    c = tok(code + "<|im_end|>", add_special_tokens=False).input_ids
    if len(p) + len(c) > max_len:
        return None
    return torch.tensor(p + c), len(p)


def _chunk_logp(h, w, tgt):
    logits = (h @ w.T).float()
    return logits.log_softmax(-1).gather(-1, tgt.unsqueeze(-1)).squeeze(-1)


def completion_logps(model, ids, plen, chunk=1024):
    """Per-token log-probs of the completion part of one sequence (1-D tensor, length len(ids) - plen).
    Memory-safe: the 248k-vocabulary logits are computed over the completion only, in chunks of `chunk` positions,
    each chunk under activation checkpointing (exact gradients, never the full [L, V] fp32 table)."""
    lm = model.get_base_model() if hasattr(model, "get_base_model") else model
    ids = ids.unsqueeze(0).to(lm.device)
    h = lm.model(input_ids=ids, use_cache=False).last_hidden_state[0, plen - 1:-1]
    tgt = ids[0, plen:]
    w = lm.lm_head.weight
    parts = []
    for s in range(0, h.shape[0], chunk):
        if torch.is_grad_enabled():
            parts.append(checkpoint(_chunk_logp, h[s:s + chunk], w, tgt[s:s + chunk], use_reentrant=False))
        else:
            parts.append(_chunk_logp(h[s:s + chunk], w, tgt[s:s + chunk]))
    return torch.cat(parts)


def make_model(args):
    from peft import LoraConfig, PeftModel, get_peft_model
    model, tok = load(args.model, train=True)
    model.config.use_cache = False
    model.gradient_checkpointing_enable(gradient_checkpointing_kwargs={"use_reentrant": False})
    model.enable_input_require_grads()
    if args.init:
        model = PeftModel.from_pretrained(model, args.init, is_trainable=True)
    else:
        cfg = LoraConfig(r=args.rank, lora_alpha=args.alpha, lora_dropout=args.dropout, target_modules=LORA_TARGETS,
                         bias="none", task_type="CAUSAL_LM")
        model = get_peft_model(model, cfg)
    model.train()
    n_train = sum(p.numel() for p in model.parameters() if p.requires_grad)
    n_all = sum(p.numel() for p in model.parameters())
    print(f"trainable {n_train / 1e6:.1f}M of {n_all / 1e6:.0f}M params ({100 * n_train / n_all:.2f}%)", flush=True)
    return model, tok


def schedule(step, total, warmup, floor):
    """Linear warmup, then cosine from 1 down to `floor` (fraction of the peak lr)."""
    if step < warmup:
        return (step + 1) / warmup
    return floor + (1 - floor) * 0.5 * (1 + math.cos(math.pi * (step - warmup) / max(1, total - warmup)))


def run(args):
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    rows = [json.loads(l) for l in Path(args.data).read_text(encoding="utf-8").splitlines() if l.strip()]
    model, tok = make_model(args)
    rng = random.Random(args.seed)
    torch.manual_seed(args.seed)

    if args.mode == "rpo":
        for m in model.modules():
            if isinstance(m, torch.nn.Dropout):
                m.p = 0.0
    if args.mode == "sft":
        data = []
        for r in rows:
            e = encode(tok, r["subject"], r["code"], args.max_len)
            if e is None:
                print("SKIP too long:", r["subject"], flush=True)
            else:
                data.append(e)
    else:
        data = []
        for r in rows:
            c, rj = encode(tok, r["subject"], r["chosen"], args.max_len), encode(tok, r["subject"], r["rejected"], args.max_len)
            if c is None or rj is None:
                print("SKIP pair too long:", r["subject"], flush=True)
                continue
            data.append((c, rj))
        # reference log-probs = the init adapter, before any update (adapter weights are the init ones right now)
        model.eval()
        t = time.time()
        with torch.no_grad():
            refs = [(completion_logps(model, *c).sum().item(), completion_logps(model, *rj).sum().item()) for c, rj in data]
        model.train()
        print(f"reference log-probs for {len(data)} pairs in {time.time() - t:.0f}s", flush=True)

    n = len(data)
    steps_per_epoch = math.ceil(n / args.accum)
    total = steps_per_epoch * args.epochs
    warmup = max(1, int(args.warmup * total))
    params = [p for p in model.parameters() if p.requires_grad]
    opt = torch.optim.AdamW(params, lr=args.lr, weight_decay=args.wd, betas=(0.9, 0.999), fused=True)
    cfg = vars(args) | {"n_examples": n, "steps": total, "warmup_steps": warmup, "objective":
                        "completion-only token-mean NLL" if args.mode == "sft" else "DPO(sum logp, frozen init ref) + alpha*mean NLL(chosen)" + (
                        f", cDPO label smoothing {args.label_smoothing}" if args.mode == "rpo" and args.label_smoothing else "")}
    (out / "train_config.json").write_text(json.dumps(cfg, indent=1), encoding="utf-8")
    print(json.dumps(cfg), flush=True)
    named = [(n_, p) for n_, p in model.named_parameters() if p.requires_grad]
    probe = next((p for n_, p in named if "lora_B" in n_), params[0])
    probe_before = probe.detach().clone()
    log = []
    step, t0 = 0, time.time()
    for ep in range(args.epochs):
        order = list(range(n))
        rng.shuffle(order)
        for s0 in range(0, n, args.accum):
            group = order[s0:s0 + args.accum]
            for g in opt.param_groups:
                g["lr"] = args.lr * schedule(step, total, warmup, args.lr_floor)
            opt.zero_grad(set_to_none=True)
            stats = {"loss": 0.0}
            if args.mode == "sft":
                ntok = sum(len(data[i][0]) - data[i][1] for i in group)
                for i in group:
                    ids, plen = data[i]
                    lp = completion_logps(model, ids, plen)
                    loss = -lp.sum() / ntok
                    loss.backward()
                    stats["loss"] += loss.item()
            else:
                margins, accs, lpc, dlp = [], [], [], []
                eps = args.label_smoothing
                for i in group:
                    (c, rj), (rc, rr) = data[i], refs[i]
                    lc, lr_ = completion_logps(model, *c), completion_logps(model, *rj)
                    margin = (lc.sum() - rc) - (lr_.sum() - rr)
                    # cDPO (Mitchell 2023): eps = assumed label-flip rate; eps = 0 is plain DPO
                    pref = -(1 - eps) * F.logsigmoid(args.beta * margin) - eps * F.logsigmoid(-args.beta * margin)
                    loss = (pref + args.rpo_alpha * (-lc.mean())) / len(group)
                    loss.backward()
                    stats["loss"] += loss.item()
                    margins.append(margin.item()); accs.append(float(margin.item() > 0))
                    lpc.append(lc.mean().item()); dlp.append(abs(lc.sum().item() - rc) / len(lc))
                stats["margin"] = sum(margins) / len(margins)
                stats["acc"] = sum(accs) / len(accs)
                stats["chosen_logp_tok"] = sum(lpc) / len(lpc)      # check: drop > 0.15 nats/token = displacement
                stats["chosen_dlogp_tok"] = sum(dlp) / len(dlp)     # check: keep < 0.03 nats/token
            gn = torch.nn.utils.clip_grad_norm_(params, args.clip).item()
            opt.step()
            stats |= {"step": step + 1, "epoch": ep + 1, "lr": opt.param_groups[0]["lr"], "grad_norm": gn,
                      "elapsed_s": round(time.time() - t0)}
            log.append(stats)
            if step == 0:
                moved = (probe.detach() - probe_before).abs().max().item()
                has_grad = sum(1 for p in params if p.grad is not None and p.grad.abs().sum() > 0)
                print(f"check after step 1: params with nonzero grad {has_grad}/{len(params)}, probe param moved "
                      f"{moved:.2e}, peak VRAM {torch.cuda.max_memory_allocated() / 2**30:.1f} GB", flush=True)
            if (step + 1) % args.log_every == 0 or step + 1 == total:
                print(json.dumps({k: (round(v, 5) if isinstance(v, float) else v) for k, v in stats.items()}), flush=True)
            step += 1
            if args.save_steps and step in args.save_steps and step < total:
                model.save_pretrained(out / f"step{step}")
                print(f"saved {out / f'step{step}'}", flush=True)
        if args.save_epochs and ep + 1 in args.save_epochs and ep + 1 < args.epochs:
            model.save_pretrained(out / f"epoch{ep + 1}")
            print(f"saved {out / f'epoch{ep + 1}'}", flush=True)
    model.save_pretrained(out)
    (out / "train_log.json").write_text(json.dumps(log), encoding="utf-8")
    print(f"saved {out} after {step} steps in {time.time() - t0:.0f}s; peak VRAM "
          f"{torch.cuda.max_memory_allocated() / 2**30:.1f} GB", flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["sft", "rpo"])
    ap.add_argument("--data", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--init", default=None, help="adapter to start from (required for rpo: it is also the reference)")
    ap.add_argument("--model", default="9b")
    ap.add_argument("--rank", type=int, default=32)
    ap.add_argument("--alpha", type=int, default=32)
    ap.add_argument("--dropout", type=float, default=0.0)
    ap.add_argument("--lr", type=float, default=2e-4)
    ap.add_argument("--epochs", type=int, default=2)
    ap.add_argument("--accum", type=int, default=8, help="sequences per optimizer step (micro-batch 1)")
    ap.add_argument("--warmup", type=float, default=0.05)
    ap.add_argument("--clip", type=float, default=1.0)
    ap.add_argument("--max_len", type=int, default=4608)
    ap.add_argument("--beta", type=float, default=0.1)
    ap.add_argument("--rpo_alpha", type=float, default=0.3)
    ap.add_argument("--label_smoothing", type=float, default=0.0, help="cDPO epsilon (rpo only); 0 = plain DPO")
    ap.add_argument("--wd", type=float, default=0.0)
    ap.add_argument("--lr_floor", type=float, default=0.0, help="cosine ends at lr * lr_floor")
    ap.add_argument("--save_epochs", type=int, nargs="*", default=[])
    ap.add_argument("--save_steps", type=int, nargs="*", default=[], help="also save the adapter after these optimizer steps")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--log_every", type=int, default=5)
    args = ap.parse_args()
    if args.mode == "rpo" and not args.init:
        ap.error("rpo needs --init (the reference)")
    run(args)


if __name__ == "__main__":
    main()
