# 時価（Tick）を n 分足にまとめ、その日の VWAP を計算する。
from dataclasses import dataclass, field
from datetime import datetime

_TICK_TABLE = [(3_000, 1), (5_000, 5), (30_000, 10), (50_000, 50), (300_000, 100), (500_000, 500),
               (3_000_000, 1_000), (float("inf"), 5_000)]   # 東証の呼値（TOPIX500 以外）


def tick_size(price: float) -> float:
    for limit, tick in _TICK_TABLE:
        if price <= limit:
            return tick
    return 5_000


@dataclass
class Tick:
    symbol: str
    time: datetime
    price: float
    cum_volume: float          # その日の累計出来高（PUSH の TradingVolume と同じ考え方）


@dataclass
class Bar:
    symbol: str
    start: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float
    vwap: float                # この足の終わり時点の VWAP


@dataclass
class SymbolBars:
    """1銘柄の足と VWAP。on_tick で足が完成したらその足を返す"""
    symbol: str
    minutes: int
    bars: list = field(default_factory=list)
    _cur: Bar | None = None
    _last_cum: float = 0.0
    _pv: float = 0.0           # 価格×出来高の累計
    _v: float = 0.0            # 出来高の累計

    @property
    def vwap(self) -> float | None:
        return self._pv / self._v if self._v > 0 else None

    def _bucket(self, t: datetime) -> datetime:
        m = (t.minute // self.minutes) * self.minutes
        return t.replace(minute=m, second=0, microsecond=0)

    def on_tick(self, tk: Tick) -> Bar | None:
        dv = max(tk.cum_volume - self._last_cum, 0.0)
        self._last_cum = max(tk.cum_volume, self._last_cum)
        if dv > 0:
            self._pv += tk.price * dv
            self._v += dv
        start = self._bucket(tk.time)
        done = None
        if self._cur is not None and start != self._cur.start:
            done = self._close_bar()
        if self._cur is None:
            self._cur = Bar(self.symbol, start, tk.price, tk.price, tk.price, tk.price, dv, self.vwap or tk.price)
        else:
            c = self._cur
            c.high, c.low, c.close = max(c.high, tk.price), min(c.low, tk.price), tk.price
            c.volume += dv
            c.vwap = self.vwap or tk.price
        return done

    def _close_bar(self) -> Bar:
        b = self._cur
        self.bars.append(b)
        self._cur = None
        return b

    def flush(self) -> Bar | None:
        """最後の足を締める（引け後など）"""
        return self._close_bar() if self._cur is not None else None
