"""Shared pieces for the night run: paths, the exact student prompt, code extraction, the code gate, prompt splits."""
import json, re
from pathlib import Path

import os

REPO = Path(__file__).resolve().parents[1]
# the run folder: prompts, evaluations, rounds, checkpoints, logs. Default: <repo>/run (the records of our run).
NIGHT = Path(os.environ.get("UNROLL_RUN_DIR", REPO / "run")).resolve()
ENV = REPO / "brush"          # render harness, prompt and sketch contract
PROMPTS = NIGHT / "prompts"

# The prompt measured in the baseline: brush/prompt.md + these rules.
EXTRA = """

Rules that matter most (sketches that break them come out blank or broken):
- Coordinates run from 0 to 600 on both axes. The centre of the page is (300, 300). Negative numbers are OFF the page.
  Never draw around (0, 0): that is the top-left corner.
- Only brush.* calls draw anything. p5's own fill(), circle(), rect(), ellipse(), stroke() draw nothing here.
- Make the flower big: it should span roughly 250 to 450 pixels and sit near the middle, with its stem and leaves.
- Keep the whole sketch short: at most about 40 shapes and 150 lines. Use loops and small helper functions
  (for example one function that paints a petal) instead of writing out hundreds of vertices. A sketch that is too long gets cut off and crashes.
"""


def system_prompt():
    return (ENV / "prompt.md").read_text(encoding="utf-8") + EXTRA


def user_prompt(subject):
    return f"Paint {subject} in loose watercolour."


def messages(subject):
    """Exactly what the student sees, at training AND inference time."""
    return [{"role": "system", "content": system_prompt()}, {"role": "user", "content": user_prompt(subject)}]


def code_of(text):
    """Code inside the first ``` fence if there is one, else the whole reply."""
    m = re.search(r"```(?:javascript|js)?\s*\n(.*?)```", text or "", re.S)
    return (m.group(1) if m else (text or "")).strip()


_CONTRACT = json.loads((ENV / "contract.json").read_text(encoding="utf-8"))
ALLOWED_BRUSH = set(_CONTRACT["allowedBrushMethods"])
BANNED = set(_CONTRACT["bannedIdentifiers"])
ALLOWED_GLOBALS = set(_CONTRACT["allowedP5Globals"])
JS_OK = {"if", "for", "while", "switch", "return", "function", "catch", "typeof", "new", "await", "async", "of", "in",
         "parseInt", "parseFloat", "Number", "String", "Array", "Object", "Boolean", "isNaN", "isFinite", "Set", "Map",
         # p5 pure-math / colour helpers: draw nothing, so they cannot bypass p5.brush
         "lerp", "radians", "degrees", "pow", "sq", "exp", "log", "norm", "mag", "red", "green", "blue", "alpha",
         "hue", "saturation", "brightness"}


def code_gate(code):
    """Cheap static check before rendering. Returns (ok, reason).
    Rejects: banned identifiers, brush methods outside the 10 allowed, and bare calls to functions that are neither
    defined in the sketch, nor allowed p5 globals, nor plain JS (e.g. p5's fill()/ellipse(), which bypass p5.brush)."""
    if not code or "setup" not in code:
        return False, "no setup()"
    if len(code) > _CONTRACT["limits"]["maxSourceChars"]:
        return False, "too long"
    stripped = re.sub(r"//[^\n]*|/\*.*?\*/", " ", code, flags=re.S)
    stripped = re.sub(r"(['\"`])(?:\\.|(?!\1).)*\1", '""', stripped)          # drop string contents
    words = set(re.findall(r"\b[A-Za-z_$][\w$]*\b", stripped))
    defined = set(re.findall(r"\bfunction\s+([A-Za-z_$][\w$]*)", stripped))
    defined |= set(re.findall(r"\b(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=", stripped))
    defined |= set(re.findall(r"[(,]\s*([A-Za-z_$][\w$]*)\s*(?=[,)=])", stripped))   # parameters (callbacks)
    # a banned name is harmless when the sketch declares it as its own variable (e.g. `let top = 120`), except the
    # names that reach outside the page or run code, which are banned however they appear
    hard = {"eval", "Function", "import", "require", "fetch", "XMLHttpRequest", "window", "document", "globalThis",
            "localStorage", "sessionStorage", "indexedDB", "WebSocket", "Worker", "postMessage"}
    bad = sorted((words & BANNED) - (defined - hard))
    if bad:
        return False, "banned: " + ",".join(bad[:3])
    bad = sorted(set(re.findall(r"\bbrush\.(\w+)", stripped)) - ALLOWED_BRUSH)
    if bad:
        return False, "brush method not allowed: " + ",".join(bad[:3])
    calls = set(re.findall(r"(?<![\w$.])([A-Za-z_$][\w$]*)\s*\(", stripped))
    bad = sorted(calls - defined - ALLOWED_GLOBALS - JS_OK)
    if bad:
        return False, "call not allowed: " + ",".join(bad[:3])
    return True, ""


def load_split(name):
    return json.loads((PROMPTS / f"{name}.json").read_text(encoding="utf-8"))
