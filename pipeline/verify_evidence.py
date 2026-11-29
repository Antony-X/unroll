"""Verify the archived human round. Optionally verify the downloaded GitHub release assets."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
from zipfile import ZipFile

RUN = Path(__file__).resolve().parents[1] / "run"
DATA = RUN / "data"


def rows(name):
    return [json.loads(line) for line in (DATA / name).read_text(encoding="utf-8").splitlines()]


def require(actual, expected, label):
    if actual != expected:
        raise ValueError(f"{label}: found {actual}, expected {expected}")


def verify(assets=None):
    summary = json.loads((RUN / "rounds/people/summary.json").read_text())
    starter = rows("sft_starter.jsonl")
    training = json.loads((DATA / "sft_training.json").read_text())
    require(len(starter) - len(training["skipped_for_length"]), training["settings"]["n_examples"], "SFT count")
    taps, blind = rows("taps.jsonl"), rows("dev_taps.jsonl")
    require(len(taps), summary["taps"], "training taps")
    require(len({t["client"] for t in taps}), summary["people"], "training raters")
    wins = Counter(t[t["choice"]].split("|")[0] for t in blind if t["choice"] != "skip")
    observed = {"people_wins": wins["people"], "votes": wins.total(), "skips": len(blind) - wins.total(),
                "raters": len({t["client"] for t in blind})}
    require(observed, summary["blind_dev"], "blind dev")
    print(f"{len(starter)} starter rows, {training['settings']['n_examples']} trained; {len(taps)} training taps; "
          f"blind dev {wins['people']}/{wins.total()} with {observed['skips']} skip.")
    if assets is None:
        return
    manifest = json.loads((DATA / "release-manifest.json").read_text())
    for name, meta in manifest["assets"].items():
        path = assets / name
        require(path.stat().st_size, meta["bytes"], name)
        digest = hashlib.sha256()
        with path.open("rb") as f:
            for block in iter(lambda: f.read(4 * 1024 * 1024), b""):
                digest.update(block)
        require(digest.hexdigest(), meta["sha256"], name)
    with ZipFile(assets / "run-evidence.zip") as z:
        scores = {}
        for name in z.namelist():
            if name.startswith("rounds/people/judge/") and name.endswith("/result.json"):
                scores.update({k: v["score"] for k, v in json.loads(z.read(name))["cons"].items()})
        agree = compared = 0
        for t in taps:
            if t["choice"] == "skip":
                continue
            a, b = scores.get(t["a"]), scores.get(t["b"])
            if a is not None and b is not None and a != b:
                compared += 1
                agree += (t["choice"] == "a") == (a < b)
        require({"agree": agree, "n": compared}, summary["person_ai_agreement"], "human vs judge")
        coverage = json.loads((RUN / "eval/judge_answers.json").read_text())["files"]
        slots = {"codex": "judge_a", "neon": "judge_b", "claude": "audit"}
        for stage, expected in coverage.items():
            prefix = "eval/_judge/" + stage.removeprefix("compare_") + "/"
            groups = [n for n in z.namelist() if n.startswith(prefix) and n.endswith("/result.json")]
            answered = Counter()
            for name in groups:
                raw = json.loads(z.read(name))["raw"]
                answered.update({slots[slot] for slot, rank in zip(raw["judges"], raw["ranks"]) if rank})
            require({slot: [answered[slot], len(groups)] for slot in expected}, expected, stage)
        test_prompts = json.loads((RUN / "prompts/test.json").read_text())
        test_wins = 0
        gallery_dir = RUN.parent / "docs/demo/flowers"
        gallery = json.loads((gallery_dir / "study.json").read_text())
        require([g["id"] for g in gallery], [p["id"] for p in test_prompts], "gallery prompt set")
        archived_files = set(z.namelist())
        for item, displayed in zip(test_prompts, gallery):
            pid = item["id"]
            require(displayed["subject"], item["subject"], f"{pid} prompt")
            expected_images = []
            for stage in ("r4_rft", "people"):
                archive_path = f"eval/{stage}/img/{pid}_s0.png"
                if archive_path not in archived_files:
                    expected_images.append(None)
                    continue
                digest = hashlib.sha256(z.read(archive_path)).hexdigest()
                filename = digest[:16] + ".png"
                require(hashlib.sha256((gallery_dir / filename).read_bytes()).hexdigest(), digest, filename)
                expected_images.append(filename)
            require(displayed["images"], expected_images, f"{pid} displayed pair")
            group = json.loads(z.read(f"eval/_judge/test_people_final/{pid}/result.json"))
            # The historical comparison placed invalid (unranked) renders after every valid render.
            ranks = {key: val["codex"] for key, val in group["cons"].items()}
            new = ranks.get(f"people|{pid}_s0", float("inf"))
            old = ranks.get(f"r4_rft|{pid}_s0", float("inf"))
            verdict = "updated" if new < old else "previous" if new > old else "tie"
            require(displayed["archived"], verdict, f"{pid} displayed verdict")
            test_wins += (new < old) + 0.5 * (new == old)
        require([test_wins, len(test_prompts)], summary["test_ai"]["people_over_r4_rft_counts"], "held-out comparison")
        require(len(z.read("taps/rft_people.jsonl").splitlines()), summary["trained_on"], "human training rows")
        print(f"{len(manifest['assets'])} assets match SHA-256. Human/judge agreement {agree}/{compared}.")
        print(f"Judge coverage matches all {len(coverage)} evaluations. Held-out judge A score against the "
              f"previous model: {test_wins:g}/{len(test_prompts)}.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--assets", type=Path, help="folder containing all release ZIP files")
    verify(parser.parse_args().assets)
