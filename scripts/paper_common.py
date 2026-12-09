# 毎日の仮想取引（紙トレード）で、取得と計算が共通に使う部分。
#   data/paper/universe.csv      … 対象：東証プライムの内国株（C:\kabu_bot\backtest\data\universe.csv と同じ）
#   data/paper/daily/<日付>.csv  … その日の全銘柄の日足（code,open,high,low,close,volume）
#   data/paper/m1/<日付>.csv     … その日の ② 監視15銘柄の1分足（code,time,open,high,low,close,volume。時刻は日本時間の足の開始）
#   data/paper/m5/<日付>.csv     … 2026-12-09 まで使っていた5分足（今は取得しない。参考に残している）
#   data/paper/gspc.csv          … S&P500（^GSPC）の終値（date,close）
#   data/paper/fetch_status.json … 取得の記録（失敗した銘柄・日）
import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
P = ROOT / "data" / "paper"
DAILY = P / "daily"
M5 = P / "m5"
M1 = P / "m1"
GSPC = P / "gspc.csv"
FETCH_STATUS = P / "fetch_status.json"
START = "2026-11-10"          # 2026-12-09 に、1分足を遡れる最初の日（約30日前）へ早めた
JST = timezone(timedelta(hours=9))
MIN_PRICE = 300


def now_jst() -> datetime:
    return datetime.now(JST)


def universe() -> list[str]:
    return pd.read_csv(P / "universe.csv", dtype=str)["code"].tolist()


def weekdays(start: str, end: str) -> list[str]:
    d, e, out = date.fromisoformat(start), date.fromisoformat(end), []
    while d <= e:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += timedelta(days=1)
    return out


def daily_dates() -> list[str]:
    return sorted(p.stem for p in DAILY.glob("*.csv"))


def read_daily(day: str) -> pd.DataFrame:
    return pd.read_csv(DAILY / f"{day}.csv", dtype={"code": str}).set_index("code")


def panel(before: str | None = None, upto: str | None = None, n: int = 30) -> dict[str, pd.DataFrame]:
    """保存した日足を、列＝銘柄・行＝日付の表（open/high/low/close/volume）にまとめる。
    before：その日より前だけ / upto：その日まで。直近 n 営業日分"""
    ds = daily_dates()
    if before:
        ds = [d for d in ds if d < before]
    if upto:
        ds = [d for d in ds if d <= upto]
    ds = ds[-n:]
    frames = {d: read_daily(d) for d in ds}
    out = {}
    for f in ["open", "high", "low", "close", "volume"]:
        out[f] = pd.DataFrame({d: frames[d][f] for d in ds}).T if ds else pd.DataFrame()
    return out


def screen(day: str, n: int = 15, max_price: float = 2_000) -> list[str]:
    """③ の監視15銘柄：前営業日の出来高 ÷ その前20日（出来高のある日）の平均 が大きい順。
    前営業日の売買代金10億円以上・終値 300〜2,000円。出来高のある日が21日以上、前営業日に出来高がある。
    （C:\\kabu_bot\\bot\\live.py の screen_today と同じ計算を、保存した日足で行う）"""
    pn = panel(before=day, n=60)
    close, vol = pn["close"], pn["volume"]
    if close.empty:
        return []
    rows = []
    for col in close.columns:
        c, v = close[col].dropna(), vol[col].dropna()
        v = v[v > 0]
        if len(v) < 21 or c.empty or v.index[-1] != close.index[-1]:
            continue
        last_c, last_v = c.iloc[-1], v.iloc[-1]
        if last_c * last_v < 1e9 or last_c > max_price or last_c < MIN_PRICE:
            continue
        rows.append((col, last_v / v.iloc[-21:-1].mean()))
    rows.sort(key=lambda x: -x[1])
    return [c for c, _ in rows[:n]]


def load_json(path: Path, default):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def save_json(path: Path, obj) -> None:
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")
