"""Download Qwen/Qwen3.5-9B (weights + tokenizer + configs) into the default HF cache."""
import time
from huggingface_hub import snapshot_download

t = time.time()
path = snapshot_download("Qwen/Qwen3.5-9B", allow_patterns=["*.json", "*.safetensors", "*.txt", "*.model", "*.jinja", "*.py"],
                         max_workers=16)
print("done", path, f"{time.time() - t:.0f}s", flush=True)
