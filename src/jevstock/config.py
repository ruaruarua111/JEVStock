import math
import os
import tomllib
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MODEL_REPO = "convaiinnovations/laya-multilingual"
MODEL_REVISION = "1720e3e3357cfe1e281542e223f8273b0890ca34"
MAX_DOCUMENT_CHARS = 7000


@dataclass(frozen=True)
class Settings:
    root: Path = ROOT
    fast_url: str = "http://127.0.0.1:8765/v1/"
    slow_url: str = "http://127.0.0.1:8765/v1/"
    business_url: str = "http://127.0.0.1:8000/api/v1"
    profile: str = "fixture"
    slow_provider: str = "codex"
    inference_path: str = "cascade"
    # Uncalibrated Laya is overconfident. Default live cascade defers ALL booleans.
    # The high bound > 1 is supported by JEVDB and includes p == 1 in the slow band.
    cascade_low: float = 0.0
    cascade_high: float = 1.000001
    timeout: int = 300
    # Full SAIC repurchase plan is 6,123 characters. The model adapter also
    # checks the combined token budget and rejects overflow without truncation.
    max_document_chars: int = MAX_DOCUMENT_CHARS

    @property
    def runtime(self) -> Path:
        return self.root / "runtime"

    @property
    def token(self) -> str:
        configured = os.environ.get("JEVSTOCK_LOCAL_TOKEN")
        if configured:
            return configured
        path = self.runtime / "local-token"
        if not path.exists():
            raise RuntimeError("本地服务尚未初始化，请先运行 scripts/start.sh fixture 或 live")
        return path.read_text(encoding="utf-8").strip()


def settings() -> Settings:
    path = ROOT / "jevstock.toml"
    configured = tomllib.loads(path.read_text(encoding="utf-8")).get("jevdb", {}) if path.exists() else {}
    low, high = float(configured.get("cascade_low", 0.0)), float(configured.get("cascade_high", 1.000001))
    if not (math.isfinite(low) and math.isfinite(high) and 0 <= low <= high <= 1.000001):
        raise ValueError("JEVDB 级联阈值无效")
    return Settings(
        fast_url=os.environ.get("JEVSTOCK_FAST_URL", "http://127.0.0.1:8765/v1/"),
        slow_url=os.environ.get("JEVSTOCK_SLOW_URL", "http://127.0.0.1:8765/v1/"),
        business_url=os.environ.get("JEVSTOCK_API_URL", "http://127.0.0.1:8000/api/v1"),
        profile=os.environ.get("JEVSTOCK_PROFILE", "fixture"),
        cascade_low=low,
        cascade_high=high,
    )


def codex_options() -> dict:
    path = ROOT / "jevstock.toml"
    configured = tomllib.loads(path.read_text(encoding="utf-8")).get("codex", {}) if path.exists() else {}
    model = os.environ.get("JEVSTOCK_CODEX_MODEL", configured.get("model", "gpt-6.1-sol"))
    effort = os.environ.get("JEVSTOCK_CODEX_EFFORT", configured.get("reasoning_effort", "low"))
    if effort not in {"low", "medium", "high", "xhigh", "max"}:
        raise ValueError("不支持的 Codex 推理强度")
    timeout = int(configured.get("timeout_seconds", 240))
    if not 10 <= timeout <= 270:
        raise ValueError("Codex 超时必须在 10..270 秒之间，短于 JEVDB HTTP 超时")
    retry_timeout = int(configured.get("retry_timeout_seconds", 45))
    if not 10 <= retry_timeout <= timeout:
        raise ValueError("Codex 连续重连上限必须至少 10 秒且不大于单批上限")
    return {
        "model": model,
        "reasoning_effort": effort,
        "timeout_seconds": timeout,
        "retry_timeout_seconds": retry_timeout,
    }
