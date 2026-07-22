"""Configuration loader.

Reads ``config.yaml`` for tunable parameters and ``.env`` for secrets.
Never let secrets appear in yaml or in git.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv
from loguru import logger

ROOT = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Secrets:
    pushover_token: str
    pushover_user: str
    mt5_login: int | None
    mt5_password: str | None
    mt5_server: str | None
    mt5_path: str | None
    newsapi_key: str | None
    alphavantage_key: str | None


@dataclass
class Config:
    raw: dict[str, Any]
    secrets: Secrets
    root: Path = field(default_factory=lambda: ROOT)

    # ---- convenience accessors ------------------------------------------
    @property
    def trading_mode(self) -> str:
        return self.raw["mode"]["trading_mode"]

    @property
    def live_execution_confirmed(self) -> bool:
        return bool(self.raw["mode"]["live_execution_confirmed"])

    @property
    def symbols(self) -> list[str]:
        return list(self.raw["symbols"])

    @property
    def timeframes(self) -> dict[str, str]:
        return dict(self.raw["timeframes"])

    @property
    def schedule(self) -> dict[str, Any]:
        return dict(self.raw["schedule"])

    @property
    def risk(self) -> dict[str, Any]:
        return dict(self.raw["risk"])

    @property
    def strategy(self) -> dict[str, Any]:
        return dict(self.raw["strategy"])

    @property
    def news(self) -> dict[str, Any]:
        return dict(self.raw["news"])

    @property
    def notifications(self) -> dict[str, Any]:
        return dict(self.raw["notifications"])

    @property
    def logging_cfg(self) -> dict[str, Any]:
        return dict(self.raw["logging"])


def _int_or_none(v: str | None) -> int | None:
    if v is None or v == "" or v.startswith("your_") or v == "12345678":
        return None
    try:
        return int(v)
    except ValueError:
        return None


def _str_or_none(v: str | None) -> str | None:
    if v is None or v == "" or v.startswith("your_"):
        return None
    return v


def load_config(path: str | Path | None = None) -> Config:
    load_dotenv(ROOT / ".env")

    cfg_path = Path(path) if path else ROOT / "config.yaml"
    if not cfg_path.exists():
        raise FileNotFoundError(f"config.yaml not found at {cfg_path}")

    with cfg_path.open("r", encoding="utf-8") as f:
        raw = yaml.safe_load(f)

    secrets = Secrets(
        pushover_token=os.getenv("PUSHOVER_TOKEN", ""),
        pushover_user=os.getenv("PUSHOVER_USER", ""),
        mt5_login=_int_or_none(os.getenv("MT5_LOGIN")),
        mt5_password=_str_or_none(os.getenv("MT5_PASSWORD")),
        mt5_server=_str_or_none(os.getenv("MT5_SERVER")),
        mt5_path=_str_or_none(os.getenv("MT5_PATH")),
        newsapi_key=_str_or_none(os.getenv("NEWSAPI_KEY")),
        alphavantage_key=_str_or_none(os.getenv("ALPHAVANTAGE_KEY")),
    )

    cfg = Config(raw=raw, secrets=secrets)
    _validate(cfg)
    _setup_logger(cfg)
    return cfg


def _validate(cfg: Config) -> None:
    mode = cfg.trading_mode
    if mode not in ("paper", "demo", "live"):
        raise ValueError(f"invalid trading_mode: {mode!r}")
    if mode == "live" and not cfg.live_execution_confirmed:
        logger.warning(
            "trading_mode=live but live_execution_confirmed=false — "
            "the safety switch keeps you in signals-only mode."
        )
    if not cfg.symbols:
        raise ValueError("no symbols configured")
    if cfg.risk["risk_per_trade_pct"] > 2.0:
        raise ValueError(
            f"risk_per_trade_pct={cfg.risk['risk_per_trade_pct']} is too high. "
            "Refusing to run above 2% per trade."
        )
    # Live-execution safety: cannot start when credentials are missing.
    if mode == "live" and cfg.live_execution_confirmed:
        s = cfg.secrets
        missing = [
            name for name, val in (
                ("MT5_LOGIN", s.mt5_login),
                ("MT5_PASSWORD", s.mt5_password),
                ("MT5_SERVER", s.mt5_server),
            ) if not val
        ]
        if missing:
            raise ValueError(
                "trading_mode=live + live_execution_confirmed=true requires "
                f"real MT5 credentials in .env — missing: {', '.join(missing)}. "
                "Either fill them in or roll back to trading_mode=paper."
            )


def _setup_logger(cfg: Config) -> None:
    lc = cfg.logging_cfg
    log_file = ROOT / lc.get("file", "logs/trading_ki.log")
    log_file.parent.mkdir(parents=True, exist_ok=True)

    logger.remove()
    logger.add(
        lambda msg: print(msg, end=""),
        level=lc.get("level", "INFO"),
        colorize=True,
        format="<green>{time:HH:mm:ss}</green> | "
               "<level>{level:<7}</level> | "
               "<cyan>{name}</cyan>: <level>{message}</level>",
    )
    logger.add(
        log_file,
        level=lc.get("level", "INFO"),
        rotation=f"{lc.get('rotate_mb', 10)} MB",
        retention=lc.get("keep_files", 7),
        enqueue=True,
    )


def effective_live(cfg: Config) -> bool:
    """True iff both keys of the two-key launch are turned."""
    return cfg.trading_mode == "live" and cfg.live_execution_confirmed
