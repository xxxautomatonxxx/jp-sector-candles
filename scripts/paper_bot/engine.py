# 全体をつなぐ：時価 → 足と VWAP → 判断 → 安全装置 → 注文（ブローカー）→ ログ・日次記録（JSON）
import json
import logging
from datetime import datetime

from . import settings as S
from .broker import PaperBroker
from .market import SymbolBars, Tick
from .risk import RiskManager
from .strategy import VwapPullback

log = logging.getLogger("bot")


class Engine:
    def __init__(self, symbols: list[str], broker=None, mode: str = "replay"):
        self.mode = mode
        self.broker = broker or PaperBroker()
        self.risk = RiskManager()
        self.symbols = symbols
        self.bars = {s: SymbolBars(s, S.BAR_MINUTES) for s in symbols}
        self.strat = {s: VwapPullback(s) for s in symbols}
        self.last_price: dict[str, float] = {}
        self.events: list[dict] = []
        self.day: str | None = None
        log.info(f"開始：{len(symbols)} 銘柄を監視 / 注文先：{self.broker.name}")

    def _ev(self, t: datetime, symbol: str, kind: str, text: str, level=logging.INFO) -> None:
        """判断や売買の出来事を、ログと日次記録の両方に残す"""
        self.day = self.day or t.strftime("%Y-%m-%d")
        self.events.append({"time": t.strftime("%H:%M:%S"), "symbol": symbol, "kind": kind, "text": text})
        log.log(level, f"{t:%H:%M:%S} {symbol} {text}")

    def on_tick(self, tk: Tick) -> None:
        s = tk.symbol
        if s not in self.bars:
            return
        self.day = self.day or tk.time.strftime("%Y-%m-%d")
        self.last_price[s] = tk.price
        bar = self.bars[s].on_tick(tk)
        if bar is not None and bar.volume > 0:
            note = self.strat[s].on_bar(bar)
            if note:
                kind = "押し目" if "押し目の足" in note else "取りやめ" if "取りやめ" in note else "上昇中"
                self._ev(bar.start, s, kind, note)

        was_halted = self.risk.halted
        self.risk.check_global()
        if self.risk.halted and not was_halted:
            self._ev(tk.time, "-", "停止", f"停止：{self.risk.halt_reason}", logging.WARNING)
        st = self.strat[s]
        if self.risk.halted and s in self.broker.positions:
            self._sell(s, tk, "停止のため売却")
            return
        sig = st.on_tick(tk)
        if sig is None:
            return
        if sig.action == "BUY":
            ok, qty, why = self.risk.allow_buy(s, tk.price, len(self.broker.positions))
            if not ok:
                self._ev(tk.time, s, "見送り", f"買いシグナル（{sig.reason}）→ 見送り：{why}")
                st.entered = True     # 同じ押し目で何度も判定しない
                st.setup = None
                return
            self._ev(tk.time, s, "買い", f"買い：{sig.reason} → {qty}株・損切り {sig.stop:g}")
            self.risk.on_order()
            self.risk.traded_symbols.add(s)
            fill = self.broker.buy_market(s, qty, tk.price, tk.time)
            st.filled_buy(fill, sig.stop)
        elif sig.action == "SELL" and s in self.broker.positions:
            self._sell(s, tk, sig.reason)

    def _sell(self, s: str, tk: Tick, reason: str) -> None:
        self._ev(tk.time, s, "売り", f"売り：{reason}")
        self.risk.on_order()
        pnl = self.broker.sell_market(s, tk.price, tk.time, reason)
        self.risk.on_close(pnl)
        self.strat[s].filled_sell()

    def end_of_day(self) -> None:
        """引け：残っていれば最後の値段で売る（通常は 14:50 に売っているはず）"""
        for s in list(self.broker.positions):
            p = self.last_price[s]
            log.warning(f"{s} 引けまで残っていたので最後の値段 {p:g} で売却")
            pnl = self.broker.sell_market(s, p, self.broker.positions[s].time, "引け")
            self.risk.on_close(pnl)
        tr = self.broker.trades
        wins = sum(1 for x in tr if x["pnl"] > 0)
        log.info(f"終了：取引 {len(tr)} 回（勝ち {wins}・負け {len(tr) - wins}）・損益 {self.risk.realized_pnl:+,.0f} 円"
                 f"・発注 {self.risk.orders_today} 回" + (f"・停止理由：{self.risk.halt_reason}" if self.risk.halted else ""))
        self.save_record()

    def save_record(self) -> None:
        """その日の記録を logs/days/YYYY-MM-DD_モード.json に保存（日次レポートの元データ）"""
        if not self.day:
            return
        out = S.LOG_DIR / "days"
        out.mkdir(parents=True, exist_ok=True)
        trades = [{**t, "buy_time": t["buy_time"].strftime("%H:%M:%S"), "sell_time": t["sell_time"].strftime("%H:%M:%S"),
                   "pnl": round(t["pnl"]), "ret_pct": round((t["sell"] / t["buy"] - 1) * 100, 3)}
                  for t in self.broker.trades]
        rec = {"date": self.day, "mode": self.mode, "broker": self.broker.name, "symbols": self.symbols,
               "settings": {"1回の上限(円)": S.MAX_ORDER_VALUE, "同時保有": S.MAX_POSITIONS,
                            "1日の最大損失(円)": S.MAX_DAILY_LOSS, "発注上限(回)": S.MAX_ORDERS_PER_DAY},
               "summary": {"trades": len(trades), "wins": sum(t["pnl"] > 0 for t in trades),
                           "pnl": round(self.risk.realized_pnl), "orders": self.risk.orders_today,
                           "halted": self.risk.halt_reason},
               "trades": trades, "events": self.events}
        path = out / f"{self.day}_{self.mode}.json"
        path.write_text(json.dumps(rec, ensure_ascii=False, indent=1), encoding="utf-8")
        log.info(f"記録を保存：{path}")
