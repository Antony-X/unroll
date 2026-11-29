# Recovered HackDays evidence

The original starter input contains 282 sketches. The training log records six over the 4,608-token limit, leaving 276 for supervised training. The settings and skipped subjects are in `sft_training.json`. The two tap files preserve row order, displayed sides, choice and decision time. Browser identifiers were replaced with study-local labels and wall-clock timestamps removed. Both rounds involved one team member.

Run `python pipeline/verify_evidence.py` from the repository root. To verify the release, download the nine ZIP files and run `python pipeline/verify_evidence.py --assets <download-directory>`. The script verifies every size and SHA-256, then recomputes the humanâ€“judge agreement from individual records.

[Download the research release](https://github.com/Antony-X/unroll/releases/tag/hackdays-run-v1)

- `run-evidence.zip` contains 1,722 PNG renders, 5,281 judge-input JPEGs, group rankings, training rows and generated sketches from the five reported practice rounds, the human round and the listed evaluations. JPEGs include repeated presentations of the same paintings. The export omits free-form generation transcripts. It preserves 1,523 schema-conforming or empty judge reply files, including 833 empty replies. For 18 other diagnostic or non-schema replies it records only a digest. Slot names in these original records are `codex` (A) and `neon` (B).
- Eight ZIP files hold the intermediate LoRA adapters, including SFT epochs two and three, both round-one candidates and rounds two through five. Each includes the original tensor file and an adapter config with a portable base-model name and pinned revision. The final human-trained adapter is [on Hugging Face](https://huggingface.co/Antony-X/unroll-flower-painter).
- `release-manifest.json` lists exact asset sizes, digests and file counts. Unzip adapters into separate directories. The archive preserves selected run artifacts. Exact regeneration also depends on the original external judges and runtime. [Training setup](../../pipeline/README.md)
