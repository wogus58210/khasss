"""로그 + (선택) 텔레그램 알림 + 매매기록 CSV."""
from __future__ import annotations

import csv
import logging
from datetime import datetime
from pathlib import Path

import requests

log = logging.getLogger("khasss")


class Notifier:
    def __init__(self, telegram_token: str = "", chat_id: str = "", trade_log: Path | None = None):
        self.token = telegram_token
        self.chat_id = chat_id
        self.trade_log = trade_log

    def send(self, msg: str) -> None:
        log.info(msg)
        if not (self.token and self.chat_id):
            return
        try:
            requests.post(
                f"https://api.telegram.org/bot{self.token}/sendMessage",
                data={"chat_id": self.chat_id, "text": msg},
                timeout=5,
            )
        except requests.RequestException as e:  # 알림 실패가 매매를 멈추면 안 됨
            log.warning("텔레그램 전송 실패: %s", e)

    def record_trade(self, side: str, code: str, qty: int, price: int, reason: str, dry_run: bool) -> None:
        if not self.trade_log:
            return
        self.trade_log.parent.mkdir(parents=True, exist_ok=True)
        new = not self.trade_log.exists()
        with self.trade_log.open("a", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            if new:
                w.writerow(["time", "side", "code", "qty", "price", "amount", "reason", "dry_run"])
            w.writerow([datetime.now().isoformat(timespec="seconds"), side, code, qty, price, qty * price, reason, dry_run])
