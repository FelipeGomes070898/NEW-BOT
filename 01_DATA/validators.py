"""Validacao de qualidade dos ticks: ordem, duplicatas, spread invalido, lacunas, saltos."""
import json
import os
import numpy as np
import pandas as pd
import bootstrap  # noqa


def validate_ticks(df, max_gap_s=300, jump_sigma=25.0):
    """df: t_ms, bid, ask. Retorna relatorio (dict). NUNCA corrige silenciosamente."""
    r = {"n_ticks": int(len(df))}
    if df.empty:
        r["ok"] = False
        r["errors"] = ["vazio"]
        return r
    t = df.t_ms.to_numpy()
    bid = df.bid.to_numpy()
    ask = df.ask.to_numpy()
    errs, warns = [], []
    dt = np.diff(t)
    r["non_monotonic"] = int((dt < 0).sum())
    r["duplicate_rows"] = int(df.duplicated(["t_ms", "bid", "ask"]).sum())
    r["nonpositive_price"] = int(((bid <= 0) | (ask <= 0)).sum())
    r["crossed_ask_lt_bid"] = int((ask < bid).sum())
    sp = ask - bid
    r["spread_median"] = float(np.median(sp))
    r["spread_p99"] = float(np.percentile(sp, 99))
    r["spread_max"] = float(sp.max())
    # lacunas: apenas dias de semana e dentro do mesmo dia, para nao confundir com fim de semana
    ts = pd.to_datetime(t, unit="ms", utc=True)
    same_day = ts[1:].normalize() == ts[:-1].normalize()
    gaps = (dt > max_gap_s * 1000) & same_day & (ts[1:].dayofweek < 5)
    r["gaps_gt_%ds" % max_gap_s] = int(gaps.sum())
    r["largest_gap_s"] = float(dt.max() / 1000) if len(dt) else 0.0
    mid = (bid + ask) / 2
    ret = np.diff(np.log(mid[mid > 0]))
    if len(ret) > 100:
        mad = np.median(np.abs(ret - np.median(ret))) * 1.4826 + 1e-12
        r["extreme_jumps"] = int((np.abs(ret) > jump_sigma * mad).sum())
    r["first"], r["last"] = str(ts[0]), str(ts[-1])
    if r["non_monotonic"]:
        errs.append("timestamps fora de ordem")
    if r["nonpositive_price"]:
        errs.append("precos <= 0")
    if r["crossed_ask_lt_bid"]:
        warns.append("ask < bid em alguns ticks")
    if r["duplicate_rows"]:
        warns.append("linhas duplicadas")
    if r.get("extreme_jumps", 0) > 0:
        warns.append("saltos extremos: inspecione")
    r["errors"], r["warnings"], r["ok"] = errs, warns, not errs
    return r


def coverage_by_day(t_ms):
    """Ticks por dia UTC. Dias de semana sem ticks aparecem como lacunas."""
    d = pd.to_datetime(np.asarray(t_ms), unit="ms", utc=True).normalize()
    s = pd.Series(1, index=d).groupby(level=0).sum()
    full = pd.date_range(s.index.min(), s.index.max(), freq="D", tz="UTC")
    s = s.reindex(full, fill_value=0)
    return s


def coverage_report(t_ms, out_dir=None, name="coverage"):
    s = coverage_by_day(t_ms)
    wk = s[s.index.dayofweek < 5]
    missing = wk[wk == 0].index.strftime("%Y-%m-%d").tolist()
    thin = wk[(wk > 0) & (wk < 0.2 * wk[wk > 0].median())].index.strftime("%Y-%m-%d").tolist()
    rep = {"days_total": int(len(s)), "weekdays_with_no_ticks": missing, "weekdays_thin": thin,
           "n_missing": len(missing), "n_thin": len(thin)}
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
        with open(os.path.join(out_dir, f"{name}.json"), "w") as f:
            json.dump(rep, f, indent=1)
    return rep
