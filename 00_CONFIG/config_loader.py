import os
import yaml
import bootstrap

CFG_DIR = os.path.join(bootstrap.ROOT, "00_CONFIG")


def _load(name):
    with open(os.path.join(CFG_DIR, name), "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def load_all(root=None):
    """Retorna dict com settings, market, risk. Se root for dado (ex.: copia no Drive),
    le os YAMLs de root/00_CONFIG."""
    d = os.path.join(root, "00_CONFIG") if root else CFG_DIR
    out = {}
    for k, fn in (("settings", "settings.yaml"), ("market", "market_config.yaml"),
                  ("risk", "risk_config.yaml")):
        with open(os.path.join(d, fn), "r", encoding="utf-8") as f:
            out[k] = yaml.safe_load(f)
    out["warnings"] = []
    if not out["market"].get("verified", False):
        out["warnings"].append(
            "market_config.yaml NAO verificado: custos/contrato podem nao refletir a conta HFM. "
            "Resultados saem marcados como UNVERIFIED_COSTS.")
    return out
