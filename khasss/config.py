"""설정 파일(config/settings.yaml)과 환경변수(.env)를 읽어 하나의 객체로 만든다."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import time
from pathlib import Path

import yaml
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent


def _hhmm(s: str) -> time:
    h, m = str(s).split(":")
    return time(int(h), int(m))


@dataclass
class StrategyConfig:
    k: float = 0.5
    ma_window: int = 5
    max_chase_pct: float = 0.01
    min_range_pct: float = 0.005


@dataclass
class RiskConfig:
    capital_limit: int = 1_000_000
    max_positions: int = 2
    position_pct: float = 0.45
    stop_loss_pct: float = 0.02
    take_profit_pct: float = 0.0
    daily_loss_limit_pct: float = 0.03
    max_buys_per_day: int = 3


@dataclass
class ScheduleConfig:
    buy_start: time = time(9, 5)
    buy_end: time = time(14, 30)
    force_close: time = time(15, 15)
    loop_seconds: int = 10


@dataclass
class CostConfig:
    fee_pct: float = 0.00015
    tax_pct: float = 0.0020
    slippage_pct: float = 0.001


@dataclass
class Settings:
    watchlist: list[str]
    strategy: StrategyConfig = field(default_factory=StrategyConfig)
    risk: RiskConfig = field(default_factory=RiskConfig)
    schedule: ScheduleConfig = field(default_factory=ScheduleConfig)
    costs: CostConfig = field(default_factory=CostConfig)
    # 환경변수
    appkey: str = ""
    secretkey: str = ""
    mock: bool = True
    dry_run: bool = True
    telegram_token: str = ""
    telegram_chat_id: str = ""


def load_settings(path: str | Path | None = None) -> Settings:
    load_dotenv(ROOT / ".env")
    path = Path(path) if path else ROOT / "config" / "settings.yaml"
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}

    sched = raw.get("schedule", {})
    env = os.getenv("KIWOOM_ENV", "mock").strip().lower()
    if env not in ("mock", "real"):
        raise ValueError(f"KIWOOM_ENV 는 mock 또는 real 이어야 합니다: {env!r}")
    if env == "real" and os.getenv("ALLOW_REAL_TRADING", "NO") != "YES":
        raise RuntimeError(
            "실전투자(KIWOOM_ENV=real)로 실행하려면 .env 에 ALLOW_REAL_TRADING=YES 를 설정하세요."
        )

    return Settings(
        watchlist=[str(c).zfill(6) for c in raw.get("watchlist", [])],
        strategy=StrategyConfig(**raw.get("strategy", {})),
        risk=RiskConfig(**raw.get("risk", {})),
        schedule=ScheduleConfig(
            buy_start=_hhmm(sched.get("buy_start", "09:05")),
            buy_end=_hhmm(sched.get("buy_end", "14:30")),
            force_close=_hhmm(sched.get("force_close", "15:15")),
            loop_seconds=int(sched.get("loop_seconds", 10)),
        ),
        costs=CostConfig(**raw.get("costs", {})),
        appkey=os.getenv("KIWOOM_APPKEY", ""),
        secretkey=os.getenv("KIWOOM_SECRETKEY", ""),
        mock=(env == "mock"),
        dry_run=os.getenv("DRY_RUN", "true").strip().lower() != "false",
        telegram_token=os.getenv("TELEGRAM_BOT_TOKEN", ""),
        telegram_chat_id=os.getenv("TELEGRAM_CHAT_ID", ""),
    )
