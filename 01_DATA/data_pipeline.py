"""Validacao completa de uma fonte importada + construcao do cache binario."""
import json
import os
import numpy as np
import pyarrow.parquet as pq
import bootstrap  # noqa
import tick_store
import validators


def validate_source(root, symbol, source, log=print):
    man = tick_store.read_manifest(root, symbol, source)
    if not man:
        raise FileNotFoundError("fonte nao importada")
    base = tick_store.source_dir(root, symbol, source)
    bad = tick_store.verify_integrity(root, symbol, source)
    per_day, t_all, errs = {}, [], []
    for rel in sorted(man["files"]):
        df = pq.read_table(os.path.join(base, rel)).to_pandas()
        r = validators.validate_ticks(df)
        per_day[rel] = r
        t_all.append(df.t_ms.to_numpy()[::50])
        if not r["ok"]:
            errs.append(rel)
    cov = validators.coverage_report(np.concatenate(t_all), os.path.join(root, "01_DATA", "DATA_VALIDATION"),
                                     f"coverage_{source}")
    summary = {"source": source, "provenance": man["provenance"], "files": len(man["files"]),
               "corrupted_files": bad, "files_with_errors": errs,
               "files_with_warnings": [k for k, v in per_day.items() if v["warnings"]],
               "n_missing_weekdays": cov["n_missing"], "n_thin_weekdays": cov["n_thin"],
               "suspect_days": sorted(d for d, v in man.get("day_status", {}).items() if v.get("suspect"))}
    out = os.path.join(root, "01_DATA", "DATA_VALIDATION")
    os.makedirs(out, exist_ok=True)
    with open(os.path.join(out, f"validation_{source}.json"), "w") as f:
        json.dump({"summary": summary, "per_file": per_day}, f, indent=1)
    log(json.dumps(summary, indent=1))
    return summary
