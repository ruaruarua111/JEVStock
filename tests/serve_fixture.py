"""Separate process: DuckDB's native calls must not share the Python HTTP server GIL."""

import json
import os
import sys
from pathlib import Path

import uvicorn

from jevstock.models import FixtureRunner, ModelError
from jevstock.server import create_app

folder = Path(sys.argv[2])


class RecordedFixture(FixtureRunner):
    def predict(self, state, questions):
        with (folder / "inputs.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps({"state": state, "questions": questions}, ensure_ascii=False) + "\n")
        if os.environ.get("FIXTURE_FAILURE"):
            raise ModelError("injected outage")
        return super().predict(state, questions)

    def decide(self, messages, schema):
        with (folder / "inputs.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps(messages, ensure_ascii=False) + "\n")
        return super().decide(messages, schema)


runner = RecordedFixture()
app = create_app("fixture", "integration-local", runner, runner, folder / "calls.jsonl")
uvicorn.run(app, host="127.0.0.1", port=int(sys.argv[1]), log_level="error", access_log=False)
