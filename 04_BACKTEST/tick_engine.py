"""Simulador tick a tick (Numba). Execucao: compra no ASK, venda no BID, spread real do tick,
slippage adverso, comissao por lote/lado, stop em mercado (preenche no tick que cruzou), TP como limite.
Sem look-ahead: entrada so a partir do 1o tick da barra seguinte ao sinal."""
import numpy as np
from numba import njit
import bootstrap  # noqa

REASONS = {0: "open", 1: "sl", 2: "tp", 3: "time", 4: "end_of_data"}


@njit(cache=True)
def _run(bid, ask, first, last, sig, sl_pts, tp_pts, max_hold, max_spread, smult, slip, point, contract,
         comm_side, equity0, risk_pct, ruin_equity, leverage, vmin, vstep, vmax):
    nb = first.shape[0]
    cap = nb + 1
    o_ei = np.empty(cap, np.int64)
    o_xi = np.empty(cap, np.int64)
    o_dir = np.empty(cap, np.int8)
    o_lots = np.empty(cap)
    o_epx = np.empty(cap)
    o_xpx = np.empty(cap)
    o_pnl = np.empty(cap)
    o_risk = np.empty(cap)
    o_rs = np.empty(cap, np.int8)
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
            sp = float(ask[i]) - float(bid[i])
            eb = float(bid[i]) - half * sp
            ea = float(ask[i]) + half * sp
            if pos == 0:
                if traded_bar == b or sig[b] == 0:
                    break
                if sp <= max_spread and sl_pts[b] > 0:
                    d = sig[b]
                    entry = ea + slip if d == 1 else eb - slip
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
            else:
                xpx = 0.0
                rs = 0
                if i > entry_i:
                    if pos == 1:
                        if eb <= sl_px:
                            xpx = eb - slip
                            rs = 1
                        elif eb >= tp_px:
                            xpx = tp_px
                            rs = 2
                        elif b - entry_bar >= max_hold:
                            xpx = eb - slip
                            rs = 3
                    else:
                        if ea >= sl_px:
                            xpx = ea + slip
                            rs = 1
                        elif ea <= tp_px:
                            xpx = tp_px
                            rs = 2
                        elif b - entry_bar >= max_hold:
                            xpx = ea + slip
                            rs = 3
                if rs == 0 and b == nb - 1 and i == i1:
                    xpx = eb - slip if pos == 1 else ea + slip
                    rs = 4
                if rs != 0:
                    pnl = pos * (xpx - entry_px) * upp * lots - 2.0 * comm_side * lots
                    equity += pnl
                    o_ei[nt] = entry_i
                    o_xi[nt] = i
                    o_dir[nt] = pos
                    o_lots[nt] = lots
                    o_epx[nt] = entry_px
                    o_xpx[nt] = xpx
                    o_pnl[nt] = pnl
                    o_risk[nt] = risk_usd
                    o_rs[nt] = rs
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


def run_ticks(bid, ask, bars, sig, sl_pts, tp_pts, max_hold, costs):
    r = _run(np.ascontiguousarray(bid), np.ascontiguousarray(ask), bars["first"], bars["last"],
             sig, sl_pts, tp_pts, int(max_hold), costs.max_spread_pts, costs.spread_mult, costs.slip_pts,
             costs.point, costs.contract, costs.comm_side, costs.equity0, costs.risk_pct, costs.ruin_equity,
             costs.leverage, costs.vmin, costs.vstep, costs.vmax)
    keys = ("entry_i", "exit_i", "dir", "lots", "entry_px", "exit_px", "pnl", "risk_usd", "reason")
    tr = dict(zip(keys, r[:9]))
    tr["skipped_lot"], tr["skipped_margin"], tr["ruined"] = int(r[9]), int(r[10]), bool(r[11])
    return tr
