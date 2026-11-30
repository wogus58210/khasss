"""자동매매 실행: python run_bot.py"""
import logging
from datetime import datetime

from khasss.config import ROOT, load_settings
from khasss.kiwoom_client import KiwoomClient
from khasss.notifier import Notifier
from khasss.trader import Trader


def main():
    (ROOT / "logs").mkdir(exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        handlers=[
            logging.StreamHandler(),
            logging.FileHandler(ROOT / "logs" / f"bot_{datetime.now():%Y%m%d}.log", encoding="utf-8"),
        ],
    )
    s = load_settings()
    client = KiwoomClient(s.appkey, s.secretkey, mock=s.mock)
    notifier = Notifier(s.telegram_token, s.telegram_chat_id, trade_log=ROOT / "logs" / "trades.csv")
    Trader(s, client, notifier).run()


if __name__ == "__main__":
    main()
