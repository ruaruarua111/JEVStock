"""Exercise native jev_probability and write an UNLABELLED annotation worksheet."""

import json
from datetime import date

from jevstock.config import ROOT, Settings
from jevstock.data import demo_snapshot
from jevstock.experiments import collect_probabilities

result = collect_probabilities(
    demo_snapshot(),
    Settings(profile="live"),
    date(2026, 10, 15),
    ROOT / "runtime" / "probabilities-demo.jsonl",
)
print(json.dumps(result, ensure_ascii=False, indent=2))
