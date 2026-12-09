# 毎日の仮想取引（紙トレード）用のデータを yfinance から取得して data/paper/ にためる。注文は出さない。
#   1. 全銘柄（universe.csv）の日足 約3か月 → data/paper/daily/<日付>.csv（取れた銘柄だけ上書き。取れなかった銘柄は前の値を残す）
#   2. S&P500（^GSPC）の終値 → data/paper/gspc.csv
#   3. まだ計算していない日ごとに、② の監視15銘柄を前日までの日足で決めて、その日の1分足 → data/paper/m1/<日付>.csv
#      （2026-12-09 に5分足から1分足に変更。yfinance の1分足は直近約30日分まで）
# 失敗（Failed downloads / Too Many Requests など）は数回やり直し、残った失敗は fetch_status.json に書く。
import sys
import time
from datetime import date, timedelta

import pandas as pd
import yfinance as yf

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent))
import paper_common as C  # noqa: E402

CHUNK = 200


def _download(tickers: list[str], **kw) -> tuple[pd.DataFrame, list[str]]:
    """取れなかった銘柄（列が全部空・エラー）を数回やり直す。戻り値：(列=(項目,銘柄) の表, 最後まで取れなかった銘柄)"""
    got, todo = [], list(tickers)
    for attempt in range(4):
        if not todo:
            break
        if attempt:
            time.sleep(20 * attempt)
        failed = []
        for i in range(0, len(todo), CHUNK):
            part = todo[i:i + CHUNK]
            try:
                df = yf.download(part, auto_adjust=False, progress=False, threads=True, group_by="column", **kw)
            except Exception as e:  # noqa: BLE001
                print(f"  download error: {e}")
                failed += part
                continue
            if df is None or df.empty:
                failed += part
                continue
            if not isinstance(df.columns, pd.MultiIndex):     # 1銘柄だけのとき
                df.columns = pd.MultiIndex.from_product([df.columns, part])
            errs = set(getattr(getattr(yf, "shared", None), "_ERRORS", {}) or {})
            close = df["Close"]
            ok = [t for t in part if t in close.columns and close[t].notna().any() and t not in errs]
            failed += [t for t in part if t not in ok]
            if ok:
                got.append(df.loc[:, df.columns.get_level_values(1).isin(ok)])
            time.sleep(2)
        print(f"  attempt {attempt + 1}: ok {len(todo) - len(failed)} / {len(todo)}")
        todo = failed
    full = pd.concat(got, axis=1) if got else pd.DataFrame()
    return full, todo


def fetch_daily(status: dict) -> None:
    codes = C.universe()
    df, failed = _download([f"{c}.T" for c in codes], period="3mo", interval="1d")
    C.DAILY.mkdir(parents=True, exist_ok=True)
    if df.empty:
        status["daily_failed"] = [t[:-2] for t in failed]
        return
    df.index = pd.to_datetime(df.index).tz_localize(None).normalize()
    for d, row in df.iterrows():
        day = d.strftime("%Y-%m-%d")
        t = row.unstack(0)                                   # 行＝銘柄、列＝項目
        t = t.rename(columns=str.lower)[["open", "high", "low", "close", "volume"]].dropna(how="all")
        t.index = [x[:-2] for x in t.index]
        path = C.DAILY / f"{day}.csv"
        if path.exists():                                    # 取れなかった銘柄は前の値を残す
            old = C.read_daily(day)
            t = pd.concat([old[~old.index.isin(t.index)], t])
        t.index.name = "code"
        t.sort_index().to_csv(path, float_format="%.10g")
    # 取れなかった銘柄：直近10営業日の保存データに出てくるなら「取得失敗」、出てこないなら「データなし（上場廃止など）」
    recent = set()
    for day in C.daily_dates()[-11:-1]:
        recent |= set(C.read_daily(day).index)
    status["daily_failed"] = sorted(t[:-2] for t in failed if t[:-2] in recent)
    status["daily_nodata"] = sorted(t[:-2] for t in failed if t[:-2] not in recent)


def fetch_gspc(status: dict) -> None:
    df, failed = _download(["^GSPC"], period="1mo", interval="1d")
    if failed or df.empty:
        status["gspc_failed"] = True
        return
    s = df["Close"]["^GSPC"].dropna()
    new = pd.DataFrame({"date": pd.to_datetime(s.index).strftime("%Y-%m-%d"), "close": s.values})
    if C.GSPC.exists():
        old = pd.read_csv(C.GSPC, dtype={"date": str})
        new = pd.concat([old[~old["date"].isin(new["date"])], new])
    new.sort_values("date").to_csv(C.GSPC, index=False, float_format="%.4f")
    status["gspc_failed"] = False


def fetch_m1(day: str, status: dict) -> None:
    watch = C.screen(day)
    nxt = (date.fromisoformat(day) + timedelta(days=1)).isoformat()
    df, failed = _download([f"{s}.T" for s in watch], start=day, end=nxt, interval="1m")
    rows = []
    for s in watch:
        t = f"{s}.T"
        if df.empty or t not in df["Close"].columns:
            continue
        b = pd.DataFrame({k.lower(): df[k][t] for k in ["Open", "High", "Low", "Close", "Volume"]}).dropna(subset=["close"])
        b.index = pd.to_datetime(b.index).tz_convert("Asia/Tokyo").tz_localize(None)
        b = b[b.index.normalize() == pd.Timestamp(day)]
        for ts, r in b.iterrows():
            rows.append([s, ts.strftime("%H:%M"), r["open"], r["high"], r["low"], r["close"], r["volume"]])
    C.M1.mkdir(parents=True, exist_ok=True)
    out = pd.DataFrame(rows, columns=["code", "time", "open", "high", "low", "close", "volume"])
    last = out["time"].max() if len(out) else None
    st = {"watch": watch, "failed": [t[:-2] for t in failed], "last_bar": last,
          "fetched_at": C.now_jst().strftime("%Y-%m-%d %H:%M")}
    if len(out):
        out.to_csv(C.M1 / f"{day}.csv", index=False, float_format="%.10g")
    status.setdefault("m1", {})[day] = st
    print(f"  1分足 {day}: 監視 {' '.join(watch)} / 失敗 {st['failed']} / 最後の足 {last}")


def main() -> None:
    status = C.load_json(C.FETCH_STATUS, {})
    status["run_at"] = C.now_jst().strftime("%Y-%m-%d %H:%M")
    print("日足（全銘柄）"); fetch_daily(status)
    print("S&P500"); fetch_gspc(status)
    done = set(pd.read_csv(C.P / "days.csv", dtype=str)["date"]) if (C.P / "days.csv").exists() else set()
    if "--all" in sys.argv:
        done = set()
    today = C.now_jst().date().isoformat()
    have = set(C.daily_dates())
    limit = (C.now_jst().date() - timedelta(days=29)).isoformat()     # 1分足は約30日前まで
    for day in C.weekdays(max(C.START, limit), today):
        if day in done or day not in have:
            continue
        old = status.get("m1", {}).get(day)
        if old and not old["failed"] and old["last_bar"] and old["last_bar"] >= "15:00" and (C.M1 / f"{day}.csv").exists() \
                and old["watch"] == C.screen(day) and "--all" not in sys.argv:
            continue                                         # 取得済み
        fetch_m1(day, status)
    C.save_json(C.FETCH_STATUS, status)
    print(f"日足の取得失敗：{status.get('daily_failed')} / データなし：{len(status.get('daily_nodata', []))} 銘柄")


if __name__ == "__main__":
    main()
