"""Keep the offline voting demo on the same numerical update as the SDK training example."""
import json
from pathlib import Path
import re
import shutil
import subprocess
import unittest

from examples.live_training_loop import PARTS, ToyPolicy


class BrowserPolicyTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "Node.js required for the browser policy comparison")
    def test_browser_matches_training_loop(self):
        html = (Path(__file__).resolve().parents[1] / "examples/reply_training.html").read_text(encoding="utf-8")
        script = re.search(r"<script>(.*?)</script>", html, re.DOTALL).group(1)
        # Hold off page initialization so the actual browser math runs on Node without a DOM.
        math_script = script.partition("const storageKey =")[0]
        rounds = [
            ([0, 1, 2], [0, 2, 1], 0),
            ([1, 2, 0], [2, 1, 0], 1),
            ([2, 1, 2], [0, 2, 1], 1),
        ]
        probe = """
const logits = parts.map(row => row.map(() => 0));
for (const [a, b, choice] of rounds) {
  const reward = choice === 0 ? 0.5 : -0.5;
  train(logits, a, reward);
  train(logits, b, -reward);
}
console.log(JSON.stringify({parts, probabilities: logits.map(softmax)}));
"""
        run = subprocess.run(["node", "-"], text=True, capture_output=True, check=True,
                             input=math_script + "\nconst rounds = " + json.dumps(rounds) + ";\n" + probe)
        result = json.loads(run.stdout)
        model = ToyPolicy()
        for a, b, choice in rounds:
            reward = 0.5 if choice == 0 else -0.5
            model.update(tuple(a), reward, 1.0)
            model.update(tuple(b), -reward, 1.0)
        self.assertEqual(result["parts"], list(PARTS.values()))
        for slot, probabilities in zip(PARTS, result["probabilities"]):
            for actual, expected in zip(probabilities, model.probs(slot)):
                self.assertAlmostEqual(actual, expected, places=12)
