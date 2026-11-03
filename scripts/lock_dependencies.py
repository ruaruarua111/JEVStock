"""Record this isolated WSL environment, excluding the editable project itself."""

from importlib.metadata import distributions
from pathlib import Path

packages = sorted(
    {
        f"{d.metadata['Name']}=={d.version}"
        for d in distributions()
        if d.metadata["Name"].lower() not in {"jevstock", "pip", "setuptools"}
    },
    key=str.lower,
)
Path("requirements.lock.txt").write_text(
    "# Validated Ubuntu 24.04 / CPython 3.12 environment.\n"
    "# Install CPU torch separately with scripts/install_models.sh before the models extra.\n"
    + "\n".join(packages)
    + "\n",
    encoding="utf-8",
)
print(f"Recorded {len(packages)} distributions")
