"""Read a running flower tap server with unroll.tap.TapClient (the 0.1 preview's client).

    python pipeline/tap_server.py --round demo --port 8790      (in another terminal)
    python examples/client_quickstart.py http://127.0.0.1:8790
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from unroll.tap import TapClient  # noqa: E402

client = TapClient(sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8790")
pair = client.next_pair(rater="quickstart")
print(f"next pair: {pair.subject}: {pair.a} vs {pair.b} ({pair.block})")
print(f"painting {pair.a}: {len(client.image(pair.a)):,} bytes of PNG")
print(f"taps so far: {client.count()}")
results = client.results()
for subject, paintings in results.flowers.items():
    leader = results.leader(subject)
    print(f"  {subject}: {len(paintings)} paintings, leader {leader.key if leader else 'none yet'}")
