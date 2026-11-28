"""The student model: load Qwen3.5 (text-only causal LM, optional LoRA adapter) and paint in batches.

    from student import load, paint
    model, tok = load("9b", adapter="checkpoints/sft")
    rows = paint(model, tok, ["a pink cosmos", ...], n_per=8, seed=0)

Thinking is OFF (chat template with enable_thinking unset -> '<think>\\n\\n</think>\\n\\n'), the same text as in training.
"""
import glob, os, math, time
from pathlib import Path

import torch
from transformers import AutoTokenizer, Qwen3_5ForCausalLM

from common import code_of, messages

MODELS = {"9b": "Qwen/Qwen3.5-9B", "0.8b": "Qwen/Qwen3.5-0.8B"}
LORA_TARGETS = ["q_proj", "k_proj", "v_proj", "o_proj",                 # full-attention layers
                "in_proj_qkv", "in_proj_z", "in_proj_a", "in_proj_b", "out_proj",   # Gated DeltaNet layers
                "gate_proj", "up_proj", "down_proj"]                     # MLPs (vision tower is not loaded at all)
SAMPLING = {"temperature": 0.8, "top_p": 0.95, "top_k": 20}
MAX_NEW = 3600


def model_path(name):
    repo = MODELS[name]
    snaps = glob.glob(str(Path.home() / ".cache/huggingface/hub" / ("models--" + repo.replace("/", "--")) / "snapshots/*"))
    if not snaps:
        raise FileNotFoundError(repo + " not in the HF cache")
    return snaps[0]


VRAM_CAP_GB = float(os.environ.get("UNROLL_VRAM_CAP_GB", "29"))


def cap_vram():
    """Windows (WDDM) silently spills GPU allocations into shared system RAM once the card is full, which made 9B
    generation ~4x slower (measured 02:12: 30.7 GB dedicated + 7.2 GB shared for one process). Capping PyTorch's pool
    makes the caching allocator free and reuse cached blocks instead of growing past the card."""
    if torch.cuda.is_available() and VRAM_CAP_GB > 0:
        total = torch.cuda.get_device_properties(0).total_memory / 2**30
        torch.cuda.set_per_process_memory_fraction(min(1.0, VRAM_CAP_GB / total))


def load(name="9b", adapter=None, train=False):
    cap_vram()
    path = model_path(name)
    tok = AutoTokenizer.from_pretrained(path)
    tok.padding_side = "left"
    model = Qwen3_5ForCausalLM.from_pretrained(path, dtype=torch.bfloat16, device_map="cuda")
    if adapter:
        from peft import PeftModel
        model = PeftModel.from_pretrained(model, adapter, is_trainable=train)
    if not train:
        model.eval()
    return model, tok


def prompt_text(tok, subject):
    return tok.apply_chat_template(messages(subject), add_generation_prompt=True, tokenize=False)


@torch.inference_mode()
def generate_texts(model, tok, prompts, batch_size=32, seed=0, max_new=MAX_NEW, sampling=None, log=True):
    """prompts: list of chat-formatted strings. Returns list of (text, n_new_tokens, finished_with_eos)."""
    sampling = SAMPLING if sampling is None else sampling
    out = [None] * len(prompts)
    order = sorted(range(len(prompts)), key=lambda i: len(prompts[i]))   # similar lengths share a batch
    eos = [tok.convert_tokens_to_ids("<|im_end|>"), tok.eos_token_id]
    for b0 in range(0, len(order), batch_size):
        idx = order[b0:b0 + batch_size]
        enc = tok([prompts[i] for i in idx], return_tensors="pt", padding=True).to(model.device)
        torch.manual_seed(seed * 100003 + b0)
        t = time.time()
        greedy = sampling.get("temperature", 0) == 0
        gen = model.generate(**enc, max_new_tokens=max_new, do_sample=not greedy,
                             **({} if greedy else sampling), eos_token_id=eos, pad_token_id=tok.pad_token_id)
        new = gen[:, enc["input_ids"].shape[1]:]
        ntok = 0
        for j, i in enumerate(idx):
            row = new[j]
            is_end = torch.isin(row, torch.tensor(eos, device=row.device))
            n = int(is_end.nonzero()[0, 0]) if is_end.any() else len(row)
            ntok += n
            out[i] = (tok.decode(row[:n], skip_special_tokens=True), n, bool(is_end.any()))
        max_len = new.shape[1]
        del gen, new, enc, row
        torch.cuda.empty_cache()                    # hand fragmented KV-cache blocks back between batches
        if log:
            dt = time.time() - t
            print(f"  batch {b0 // batch_size + 1}/{math.ceil(len(order) / batch_size)}: {len(idx)} seqs, "
                  f"{ntok} new tokens, {dt:.0f}s, {ntok / dt:.0f} tok/s, max len {max_len}", flush=True)
    return out


def paint(model, tok, subjects, n_per=1, seed=0, batch_size=32, **kw):
    """Every subject n_per times. Returns rows {subject, k, text, code, n_tokens, finished}."""
    jobs = [(s, k) for s in subjects for k in range(n_per)]
    res = generate_texts(model, tok, [prompt_text(tok, s) for s, _ in jobs], batch_size=batch_size, seed=seed, **kw)
    return [{"subject": s, "k": k, "text": t, "code": code_of(t), "n_tokens": n, "finished": f}
            for (s, k), (t, n, f) in zip(jobs, res)]
