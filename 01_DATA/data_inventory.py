"""Inventario do que ja foi baixado/importado (lido dos manifestos; nao abre os Parquets)."""
import json
import os
import bootstrap  # noqa
import tick_store


def _dir_size(path):
    tot = 0
    for dp, _, fn in os.walk(path):
        for f in fn:
            try:
                tot += os.path.getsize(os.path.join(dp, f))
            except OSError:
                pass
    return tot


def inventory(root, symbol):
    base = os.path.join(root, "01_DATA", "RAW_TICKS", symbol)
    out = []
    if not os.path.isdir(base):
        return out
    for src in sorted(os.listdir(base)):
        if src.startswith("_"):
            continue
        man = tick_store.read_manifest(root, symbol, src)
        if not man or not man.get("files"):
            continue
        sdir = tick_store.source_dir(root, symbol, src)
        months, ticks, size = {}, 0, 0
        for rel, info in man["files"].items():
            ym = os.path.basename(rel)[:7]
            m = months.setdefault(ym, {"ym": ym, "days": 0, "ticks": 0, "suspect": 0})
            m["days"] += 1
            m["ticks"] += info["n_ticks"]
            ticks += info["n_ticks"]
            try:
                size += os.path.getsize(os.path.join(sdir, rel))
            except OSError:
                pass
        suspects = sorted(d for d, v in man.get("day_status", {}).items() if v.get("suspect"))
        for d in suspects:
            if d[:7] in months:
                months[d[:7]]["suspect"] += 1
        t_first = min(i["t_first"] for i in man["files"].values())
        t_last = max(i["t_last"] for i in man["files"].values())
        pm = None
        pdir = tick_store.processed_dir(root, symbol, src)
        if os.path.exists(os.path.join(pdir, "meta.json")):
            with open(os.path.join(pdir, "meta.json")) as f:
                pm = json.load(f)
        orig = os.path.join(root, "01_DATA", "RAW_TICKS", "_original", src, symbol)
        out.append({"source": src, "provenance": man.get("provenance"), "files": len(man["files"]),
                    "days": len(man["files"]), "ticks": ticks, "size_bytes": size,
                    "orig_bytes": _dir_size(orig) if os.path.isdir(orig) else 0,
                    "t_first": t_first, "t_last": t_last, "months": [months[k] for k in sorted(months)],
                    "suspect_days": suspects, "processed_ok": bool(pm and pm.get("n_ticks") == ticks)})
    return out
