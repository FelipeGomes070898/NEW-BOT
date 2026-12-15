"""Custos e regras de conta. Valores vem do market_config.yaml (marcado verified:false ate voce conferir)."""
from dataclasses import dataclass, replace
import bootstrap  # noqa


@dataclass(frozen=True)
class Costs:
    point: float
    contract: float
    comm_side: float
    slip_pts: float
    max_spread_pts: float
    spread_mult: float
    leverage: float
    vmin: float
    vstep: float
    vmax: float
    equity0: float
    risk_pct: float
    ruin_equity: float
    verified: bool

    def stressed(self, stress_cfg):
        return replace(self, spread_mult=self.spread_mult * stress_cfg["spread_mult"],
                       slip_pts=self.slip_pts + stress_cfg["extra_slippage_points"],
                       comm_side=self.comm_side + stress_cfg["extra_commission_per_lot_side"])


def from_config(market, risk):
    return Costs(point=10.0 ** -market["digits"], contract=float(market["contract_size"]),
                 comm_side=float(market["commission_per_lot_per_side_usd"]),
                 slip_pts=float(market["slippage_points"]), max_spread_pts=float(market["max_spread_points"]),
                 spread_mult=1.0, leverage=float(market["leverage"]), vmin=float(market["volume_min"]),
                 vstep=float(market["volume_step"]), vmax=float(market["volume_max"]),
                 equity0=float(risk["initial_capital"]), risk_pct=float(risk["risk_per_trade_pct"]),
                 ruin_equity=float(risk["initial_capital"]) * float(risk["ruin_equity_frac"]),
                 verified=bool(market.get("verified", False)))
