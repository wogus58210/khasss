"""API 연결 확인용 (주문 안 함): python check_connection.py"""
from khasss.config import load_settings
from khasss.kiwoom_client import KiwoomClient

s = load_settings()
c = KiwoomClient(s.appkey, s.secretkey, mock=s.mock)
print("환경:", "모의투자" if s.mock else "실전", "/ DRY_RUN:", s.dry_run)
c.token()
print("토큰 발급 OK")
print("주문가능금액:", f"{c.orderable_cash():,}원")
print("보유종목:", c.holdings() or "없음")
for code in s.watchlist:
    q = c.quote(code)
    print(f"  {code} {q['name']}: 현재가 {q['price']:,} 시가 {q['open']:,}")
