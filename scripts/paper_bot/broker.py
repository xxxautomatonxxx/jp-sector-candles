# 注文の実行。PaperBroker は本物の注文を出さず、時価で約定したことにする（紙トレード）。
# 本物の注文を出す LiveBroker は、公式リファレンスを確認してから別に作る（まだ無い）。
import logging
from dataclasses import dataclass
from datetime import datetime

from . import settings as S
from .market import tick_size

log = logging.getLogger("bot")


@dataclass
class Position:
    symbol: str
    qty: int
    price: float
    time: datetime


class PaperBroker:
    name = "紙トレード（注文は出しません）"

    def __init__(self):
        self.positions: dict[str, Position] = {}
        self.trades: list[dict] = []

    def buy_market(self, symbol: str, qty: int, price: float, t: datetime) -> float:
        fill = price + tick_size(price) * S.PAPER_SLIPPAGE_TICKS
        self.positions[symbol] = Position(symbol, qty, fill, t)
        log.info(f"  [約定] 買い {symbol} {qty}株 @ {fill:g}（{qty * fill:,.0f} 円）")
        return fill

    def sell_market(self, symbol: str, price: float, t: datetime, reason: str) -> float:
        p = self.positions.pop(symbol)
        fill = price - tick_size(price) * S.PAPER_SLIPPAGE_TICKS
        pnl = (fill - p.price) * p.qty
        self.trades.append({"symbol": symbol, "qty": p.qty, "buy_time": p.time, "buy": p.price,
                            "sell_time": t, "sell": fill, "pnl": pnl, "reason": reason})
        log.info(f"  [約定] 売り {symbol} {p.qty}株 @ {fill:g}  損益 {pnl:+,.0f} 円（{reason}）")
        return pnl
