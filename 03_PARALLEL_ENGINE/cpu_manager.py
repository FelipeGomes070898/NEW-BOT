"""Mede os recursos REAIS da sessao (Colab varia) e dimensiona o numero de processos."""
import os
import shutil
import bootstrap  # noqa


def _mem_gb():
    try:
        import psutil
        v = psutil.virtual_memory()
        return v.total / 2**30, v.available / 2**30
    except Exception:
        info = {}
        with open("/proc/meminfo") as f:
            for ln in f:
                k, v = ln.split(":")
                info[k] = int(v.split()[0]) / 2**20
        return info["MemTotal"], info.get("MemAvailable", info["MemFree"])


def detect_resources():
    try:
        cores = len(os.sched_getaffinity(0))
    except Exception:
        cores = os.cpu_count() or 1
    total, avail = _mem_gb()
    return {"cores": cores, "ram_total_gb": round(total, 2), "ram_available_gb": round(avail, 2),
            "gpu_present": shutil.which("nvidia-smi") is not None,
            "note": "GPU nao e usada: o backtest tick a tick e limitado por CPU/memoria."}


def plan_workers(par_cfg, res, per_worker_gb=0.6):
    reserve = int(par_cfg.get("reserve_cores", 0))
    want = par_cfg.get("max_workers", "auto")
    by_cpu = max(1, res["cores"] - reserve) if want == "auto" else int(want)
    by_ram = max(1, int(res["ram_available_gb"] * float(par_cfg.get("ram_fraction", 0.75)) / per_worker_gb))
    n = max(1, min(by_cpu, by_ram))
    return {"workers": n, "limited_by": "ram" if by_ram < by_cpu else "cpu", **res}


def worker_limits(par_cfg, res, per_worker_gb=0.6):
    """Para o painel: padrao (nucleos - reserva), maximo por CPU e maximo seguro por RAM."""
    plan = plan_workers(par_cfg, res, per_worker_gb)
    by_ram = max(1, int(res["ram_available_gb"] * float(par_cfg.get("ram_fraction", 0.75)) / per_worker_gb))
    return {"default": plan["workers"], "max_cpu": res["cores"], "max_ram": by_ram, **res}
