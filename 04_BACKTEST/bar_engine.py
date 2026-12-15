"""Simulador em BARRAS-BASE (M1 ou 1 s) com regra PESSIMISTA dentro da barra: se SL e TP cabem na mesma barra,
vale o SL. Mesmas regras de custo/lote do motor de ticks (compra no ASK, venda no BID, slippage, comissao, lote minimo).
SO para pre-triagem/conferencia: nao ve a ordem real dos ticks, entao NUNCA aprova robo."""
import numpy as np
from numba import njit
import bootstrap  # noqa


def bars_from_base(base, tf_seconds):
    """Barras de sinal (tf) a partir das barras-base reais. first/last = indices das barras-base."""
    t = np.asarray(base.t)
    if len(t) == 0:
        z = np.zeros(0)
        return {k: z for k in ("time", "open", "high", "low", "close", "spread", "first", "last")}
    tf_ms = tf_seconds * 1000
    bins = t // tf_ms
    st = np.concatenate(([0], np.flatnonzero(np.diff(bins)) + 1))
    en = np.concatenate((st[1:] - 1, [len(t) - 1]))
    sp = (base.ao.astype(np.float64) - base.bo)
    return {"time": bins[st] * tf_ms, "open": base.bo[st].astype(np.float64), "close": base.bc[en].astype(np.float64),
            "high": np.maximum.reduceat(base.bh, st).astype(np.float64),
            "low": np.minimum.reduceat(base.bl, st).astype(np.float64),
            "spread": np.add.reduceat(sp, st) / (en - st + 1), "first": st.astype(np.int64), "last": en.astype(np.int64)}


@njit(cache=True)
def _run(bo, bh, bl, bc, ao, ah, al, ac, first, last, sig, sl_pts, tp_pts, max_hold, max_spread, smult, slip,
         point, contract, comm_side, equity0, risk_pct, ruin_equity, leverage, vmin, vstep, vmax):
    nb = first.shape[0]
    cap = nb + 1
    o_ei = np.empty(cap, np.int64); o_xi = np.empty(cap, np.int64); o_dir = np.empty(cap, np.int8)
    o_lots = np.empty(cap); o_epx = np.empty(cap); o_xpx = np.empty(cap); o_pnl = np.empty(cap)
    o_risk = np.empty(cap); o_rs = np.empty(cap, np.int8)
    nt = 0
    equity = equity0
    pos = 0
    entry_bar = -1
    entry_i = -1
    traded_bar = -1
    entry_px = 0.0
    sl_px = 0.0
    tp_px = 0.0
    lots = 0.0
    risk_usd = 0.0
    skipped_lot = 0
    skipped_margin = 0
    ruined = 0
    upp = point * contract
    half = (smult - 1.0) * 0.5
    for b in range(nb):
        if pos == 0 and sig[b] == 0:
            continue
        i = first[b]
        i1 = last[b]
        while i <= i1:
            sp0 = float(ao[i]) - float(bo[i])
            if pos == 0:
                if traded_bar == b or sig[b] == 0:
                    break
                if sp0 <= max_spread and sl_pts[b] > 0:
                    d = sig[b]
                    entry = (float(ao[i]) + half * sp0 + slip) if d == 1 else (float(bo[i]) - half * sp0 - slip)
                    rpl = sl_pts[b] * upp
                    lt = np.floor(equity * risk_pct / 100.0 / rpl / vstep + 1e-9) * vstep
                    if lt > vmax:
                        lt = vmax
                    if lt < vmin:
                        skipped_lot += 1
                        traded_bar = b
                        break
                    if lt * contract * entry * point / leverage > equity * 0.9:
                        skipped_margin += 1
                        traded_bar = b
                        break
                    pos = d
                    entry_bar = b
                    entry_i = i
                    entry_px = entry
                    sl_px = entry - d * sl_pts[b]
                    tp_px = entry + d * tp_pts[b]
                    lots = lt
                    risk_usd = lt * rpl
            if pos != 0:
                xpx = 0.0
                rs = 0
                if b - entry_bar >= max_hold and i == first[b] and i > entry_i:
                    # saida por tempo: na abertura da barra
                    xpx = (float(bo[i]) - slip) if pos == 1 else (float(ao[i]) + slip)
                    rs = 3
                else:
                    if pos == 1:
                        lo_ = float(bl[i]) - half * sp0
                        hi_ = float(bh[i]) - half * sp0
                        if lo_ <= sl_px:                      # PESSIMISTA: SL antes do TP na mesma barra
                            xpx = min(sl_px, float(bo[i]) - half * sp0) - slip if i > entry_i else sl_px - slip
                            rs = 1
                        elif hi_ >= tp_px:
                            xpx = tp_px
                            rs = 2
                    else:
                        hi_ = float(ah[i]) + half * sp0
                        lo_ = float(al[i]) + half * sp0
                        if hi_ >= sl_px:
                            xpx = max(sl_px, float(ao[i]) + half * sp0) + slip if i > entry_i else sl_px + slip
                            rs = 1
                        elif lo_ <= tp_px:
                            xpx = tp_px
                            rs = 2
                if rs == 0 and b == nb - 1 and i == i1:
                    xpx = (float(bc[i]) - slip) if pos == 1 else (float(ac[i]) + slip)
                    rs = 4
                if rs != 0:
                    pnl = pos * (xpx - entry_px) * upp * lots - 2.0 * comm_side * lots
                    equity += pnl
                    o_ei[nt] = entry_i; o_xi[nt] = i; o_dir[nt] = pos; o_lots[nt] = lots
                    o_epx[nt] = entry_px; o_xpx[nt] = xpx; o_pnl[nt] = pnl; o_risk[nt] = risk_usd; o_rs[nt] = rs
                    nt += 1
                    pos = 0
                    traded_bar = b
                    if equity <= ruin_equity:
                        ruined = 1
                        return (o_ei[:nt], o_xi[:nt], o_dir[:nt], o_lots[:nt], o_epx[:nt], o_xpx[:nt],
                                o_pnl[:nt], o_risk[:nt], o_rs[:nt], skipped_lot, skipped_margin, ruined)
            i += 1
    return (o_ei[:nt], o_xi[:nt], o_dir[:nt], o_lots[:nt], o_epx[:nt], o_xpx[:nt], o_pnl[:nt],
            o_risk[:nt], o_rs[:nt], skipped_lot, skipped_margin, ruined)


def run_bars(base, bars, sig, sl_pts, tp_pts, max_hold, costs):
    c = np.ascontiguousarray
    f64 = lambda x: c(np.asarray(x, dtype=np.float64))
    r = _run(f64(base.bo), f64(base.bh), f64(base.bl), f64(base.bc), f64(base.ao), f64(base.ah), f64(base.al),
             f64(base.ac), bars["first"], bars["last"], sig, sl_pts, tp_pts, int(max_hold), costs.max_spread_pts,
             costs.spread_mult, costs.slip_pts, costs.point, costs.contract, costs.comm_side, costs.equity0,
             costs.risk_pct, costs.ruin_equity, costs.leverage, costs.vmin, costs.vstep, costs.vmax)
    keys = ("entry_i", "exit_i", "dir", "lots", "entry_px", "exit_px", "pnl", "risk_usd", "reason")
    tr = dict(zip(keys, r[:9]))
    tr["skipped_lot"], tr["skipped_margin"], tr["ruined"] = int(r[9]), int(r[10]), bool(r[11])
    return tr
