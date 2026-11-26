"""Local model preferences. Secret values never belong in API response objects."""

from __future__ import annotations

import json
import os
import threading
import tomllib
import uuid
from hashlib import sha256
from pathlib import Path
from typing import Literal

from cryptography.fernet import Fernet, InvalidToken
from pydantic import Field, SecretStr, field_validator

from .config import ROOT, codex_options
from .data import StrictModel


class ProviderUpdate(StrictModel):
    mode: Literal["login", "api"] = "api"
    model: str = Field(min_length=1, max_length=120, pattern=r"^[A-Za-z0-9._/-]+$")
    timeout_seconds: int = Field(default=60, ge=10, le=270)
    api_key: SecretStr | None = None
    clear_key: bool = False


class SlowAgentProfile(StrictModel):
    model: str = Field(default="gpt-6-astra", min_length=1, max_length=120, pattern=r"^[A-Za-z0-9._/-]+$")
    reasoning_effort: Literal["low", "medium", "high", "xhigh", "max"] = "max"


class AgentPoolUpdate(StrictModel):
    priority: list[Literal["deepseek", "gpt_astra"]] = Field(
        default_factory=lambda: ["deepseek", "gpt_astra"]
    )
    fallback_on_unavailable: bool = True
    gpt_astra: SlowAgentProfile = Field(default_factory=SlowAgentProfile)

    @field_validator("priority")
    @classmethod
    def unique_priority(cls, values):
        if len(values) != len(set(values)):
            raise ValueError("Agent 优先级不能包含重复角色")
        return values


class ProviderSettings:
    def __init__(self, root: Path = ROOT):
        self.root = root
        self.path = root / "config/local/providers.enc"
        self.key_path = root / "runtime/credentials.key"
        self.legacy = root / "config/local/providers.toml"
        self.lock = threading.RLock()

    def _fernet(self, create=False):
        if not self.key_path.exists():
            if not create:
                raise ValueError("本机解密文件缺失，请重新填写模型凭据")
            self.key_path.parent.mkdir(parents=True, exist_ok=True)
            try:
                descriptor = os.open(self.key_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            except FileExistsError:
                pass
            else:
                with os.fdopen(descriptor, "wb") as file:
                    file.write(Fernet.generate_key())
        return Fernet(self.key_path.read_bytes())

    def _read(self):
        if not self.path.exists():
            return {}
        try:
            return json.loads(self._fernet().decrypt(self.path.read_bytes()))
        except (InvalidToken, ValueError, OSError) as exc:
            raise ValueError("本地模型配置无法解密；未回退到其他凭据，请重新配置") from exc

    def _write(self, values):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = self._fernet(create=True).encrypt(json.dumps(values).encode())
        temporary = self.path.with_suffix(".tmp")
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(descriptor, "wb") as file:
            file.write(payload)
        os.replace(temporary, self.path)
        self.path.chmod(0o600)

    def options(self, provider):
        if provider not in {"deepseek", "codex"}:
            raise ValueError("未知模型服务")
        with self.lock:
            stored = self._read().get(provider, {})
            legacy = (
                tomllib.loads(self.legacy.read_text(encoding="utf-8")).get(provider, {})
                if self.legacy.exists()
                else {}
            )
            defaults = (
                {"mode": "api", "model": "deepseek-flash", "timeout_seconds": 60}
                if provider == "deepseek"
                else {
                    "mode": "login",
                    "model": codex_options()["model"],
                    "timeout_seconds": codex_options()["timeout_seconds"],
                }
            )
            values = {**defaults, **legacy, **stored}
            env_name = "DEEPSEEK_API_KEY" if provider == "deepseek" else "OPENAI_API_KEY"
            values["api_key"] = os.environ.get(env_name) or values.get("api_key", "")
            values["key_source"] = (
                "environment"
                if os.environ.get(env_name)
                else "encrypted"
                if stored.get("api_key")
                else "legacy"
                if legacy.get("api_key")
                else "none"
            )
            values["revision"] = stored.get("revision", "legacy")
            return values

    def public(self):
        result = {}
        for provider in ("deepseek", "codex"):
            values = self.options(provider)
            result[provider] = {
                k: values[k] for k in ("mode", "model", "timeout_seconds", "key_source", "revision")
            }
            result[provider].update(
                key_configured=bool(values["api_key"]),
                key_mask="••••••••" if values["api_key"] else "",
                storage="config/local/providers.enc",
            )
        return {"providers": result, "agent_pool": self.pool()}

    def pool(self):
        with self.lock:
            stored = self._read().get("agent_pool", {})
            values = AgentPoolUpdate.model_validate({k: v for k, v in stored.items() if k != "revision"})
            connections = {
                provider: {
                    k: options.get(k) for k in ("revision", "mode", "model", "timeout_seconds", "key_source")
                }
                for provider in ("deepseek", "codex")
                for options in [self.options(provider)]
            }
            revision = sha256(
                json.dumps(
                    {
                        "pool": values.model_dump(),
                        "stored_revision": stored.get("revision", "default"),
                        "connections": connections,
                        "codex_defaults": codex_options(),
                    },
                    sort_keys=True,
                ).encode()
            ).hexdigest()
            return {**values.model_dump(), "revision": revision}

    def save_pool(self, update: AgentPoolUpdate):
        with self.lock:
            values = self._read()
            values["agent_pool"] = {**update.model_dump(), "revision": uuid.uuid4().hex}
            self._write(values)
            return self.pool()

    def save(self, provider, update: ProviderUpdate):
        if provider not in {"deepseek", "codex"} or provider == "deepseek" and update.mode != "api":
            raise ValueError("该服务不支持所选认证方式")
        secret = update.api_key.get_secret_value().strip() if update.api_key else ""
        if any(c.isspace() for c in secret) or len(secret) > 1024:
            raise ValueError("密钥不能包含空白，长度不可超过 1024 字符")
        with self.lock:
            values = self._read()
            old = self.options(provider)
            key = "" if update.clear_key else secret or old["api_key"]
            if update.mode == "api" and not key and not update.clear_key:
                raise ValueError("API 模式需要填写密钥；留空只会保留已保存的密钥")
            values[provider] = {
                "mode": update.mode,
                "model": update.model,
                "timeout_seconds": update.timeout_seconds,
                "api_key": key,
                "revision": uuid.uuid4().hex,
            }
            self._write(values)
            return self.public()

    def migrate_legacy(self):
        """Move the user's existing key once, after encrypted round-trip validation."""
        if not self.legacy.exists():
            return False
        legacy = tomllib.loads(self.legacy.read_text(encoding="utf-8"))
        moved = False
        for provider in ("deepseek", "codex"):
            values = legacy.get(provider, {})
            if values.get("api_key"):
                current = self.options(provider)
                self.save(
                    provider,
                    ProviderUpdate(
                        mode=current["mode"],
                        model=current["model"],
                        timeout_seconds=current["timeout_seconds"],
                        api_key=SecretStr(values["api_key"]),
                    ),
                )
                if self._read().get(provider, {}).get("api_key") != values["api_key"]:
                    raise ValueError("凭据迁移未通过回读校验，原文件已保留")
                moved = True
        if moved:
            lines = []
            for section, values in legacy.items():
                lines.append(f"[{section}]")
                for key, value in values.items():
                    lines.append(f"{key} = {json.dumps('' if key == 'api_key' else value)}")
                lines.append("")
            self.legacy.write_text(
                "# Keys are now encrypted in providers.enc.\n" + "\n".join(lines), encoding="utf-8"
            )
        return moved
