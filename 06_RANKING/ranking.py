"""Aprovacao por REGRAS ESTATISTICAS independentes. Nenhuma IA aprova um robo."""
from scipy.stats import norm
import bootstrap  # noqa


def classify(rec, risk_cfg, vault_trials):
    """rec: dict com vault, folds (lista de metricas), mc, stress, plateau. Retorna (tier, motivos)."""
    why = []
    v = rec["vault"]
    if v.get("ruined") or any(f.get("ruined") for f in rec["folds"]):
        why.append("ruina simulada em alguma janela")
    if v["n_trades"] < risk_cfg["min_trades_vault"]:
        why.append(f"poucas operacoes no cofre ({v['n_trades']})")
    if v["net"] <= 0:
        why.append("resultado liquido do cofre <= 0")
    if not rec["stress"]["passes"]:
        why.append("nao sobrevive ao estresse de custos")
    if not rec["mc"].get("ok"):
        why.append("Monte Carlo inconclusivo")
    if why:
        return "REPROVADA", why
    nf = len(rec["folds"])
    pos_frac = sum(1 for f in rec["folds"] if f["n_trades"] >= 10 and f["net"] > 0) / max(nf, 1)
    t = rec["vault_t"]
    t_bonf = float(norm.isf(0.05 / max(vault_trials, 1)))
    t_req = {"A": t_bonf, "B": 1.645, "C": 0.0}
    plateau_ok = rec["plateau"].get("IS", 0) >= risk_cfg["robustness"]["min_neighbor_profitable_frac"]
    for tier in ("A", "B", "C"):
        c = risk_cfg["tiers"][tier]
        ok = (v["pf"] >= c["min_pf"] and rec["mc"]["dd_p95_pct"] <= c["max_mc_dd_p95_pct"]
              and pos_frac >= c["min_pos_folds_frac"] and rec["mc"]["ruin_prob"] <= c["max_ruin_prob"]
              and t >= t_req[tier] and (plateau_ok or tier == "C"))
        if ok:
            return tier, [f"t_cofre={t:.2f} (exigido {t_req[tier]:.2f}), folds+={pos_frac:.0%}, "
                          f"DD95%={rec['mc']['dd_p95_pct']:.1f}, ruina={rec['mc']['ruin_prob']:.1%}"]
    return "REPROVADA", [f"nao atingiu criterios minimos (t={t:.2f}, PF={v['pf']:.2f}, folds+={pos_frac:.0%})"]
