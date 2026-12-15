import copy
import os
import bootstrap  # noqa
import config_loader
import orchestrator
import tick_store
import pytest
from helpers import dataset


def test_pipeline_end_to_end_on_test_data(tmp_path):
    cfg = config_loader.load_all()
    cfg = copy.deepcopy(cfg)
    cfg["settings"]["periods"].update(holdout_months=1, validation_folds=3)
    cfg["settings"]["parallel"]["max_workers"] = 2
    cfg["settings"]["monte_carlo"]["n_sims"] = 300
    root = str(tmp_path)
    os.makedirs(os.path.join(root, "07_MQL5", "APPROVED_EAS"))
    ds = dataset(days=170, step_s=4, seed=11)
    ov = dict(population=50, generations=2, min_trades_screen=15, top_k_validation=12, top_k_vault=4)
    out = orchestrator.run_pipeline(root, "t1", cfg, ds=ds, test_mode=True, overrides=ov, log=lambda *a: None)
    s = out["summary"]
    assert s["tested_in_sample"] >= 50
    # resume: segunda execucao nao reavalia nada e o cofre nao e reutilizado
    out2 = orchestrator.run_pipeline(root, "t1", cfg, ds=ds, test_mode=True, overrides=ov, log=lambda *a: None)
    assert out2["summary"]["tested_in_sample"] == s["tested_in_sample"]
    # em modo de teste nenhum EA e exportado
    assert os.listdir(os.path.join(root, "07_MQL5", "APPROVED_EAS")) == []


def test_pipeline_refuses_fake_data_in_real_mode(tmp_path):
    cfg = config_loader.load_all()
    with pytest.raises(tick_store.FakeDataError):
        orchestrator.run_pipeline(str(tmp_path), "x", cfg, ds=dataset(days=30), test_mode=False)


def _control(tmp_path, structure, seed):
    cfg = copy.deepcopy(config_loader.load_all())
    cfg["settings"]["periods"].update(holdout_months=2, validation_folds=3)
    cfg["settings"]["monte_carlo"]["n_sims"] = 500
    ds = dataset(days=420, step_s=5, seed=seed, structure=structure)
    ov = dict(population=400, generations=3, top_k_validation=60, top_k_vault=10)
    return orchestrator.run_pipeline(str(tmp_path), "c", cfg, ds=ds, test_mode=True, overrides=ov, log=lambda *a: None)


def test_negative_control_random_walk_approves_nothing(tmp_path):
    t = _control(tmp_path, False, 21)["summary"]["tiers"]
    assert t["A"] == 0 and t["B"] == 0


def test_positive_control_detects_planted_structure(tmp_path):
    t = _control(tmp_path, True, 21)["summary"]["tiers"]
    assert t["A"] + t["B"] + t["C"] >= 1


def test_prescreen_runs_before_ticks_and_never_touches_later_data(tmp_path):
    import numpy as np
    import tick_store
    from helpers import synthetic_ticks, base_from_ticks
    cfg = copy.deepcopy(config_loader.load_all())
    cfg["settings"]["periods"].update(holdout_months=1, validation_folds=3)
    cfg["settings"]["monte_carlo"]["n_sims"] = 200
    cfg["settings"]["prescreen"].update(min_days=30, min_trades=5)
    t, b, a = synthetic_ticks(days=330, step_s=5, seed=21)
    cut = int(np.searchsorted(t, t[0] + 110 * 86_400_000))
    base = base_from_ticks(t[:cut], b[:cut], a[:cut], 60)             # historico M1 so ANTES dos ticks
    ds = tick_store.TickDataset(t[cut:], b[cut:], a[cut:], 0.01, {"provenance": "synthetic_test_only"}, _test_only=True)
    ov = dict(population=40, generations=2, min_trades_screen=10, top_k_validation=8, top_k_vault=3)
    logs = []
    out = orchestrator.run_pipeline(str(tmp_path), "p1", cfg, ds=ds, test_mode=True, overrides=ov, log=lambda *x: logs.append(" ".join(map(str, x))),
                                    prescreen_base=base)
    assert any("pre-triagem M1" in l and "dias reais" in l for l in logs)
    assert any("seguem para o teste em ticks" in l for l in logs)
    import task_scheduler as ts
    st = ts.ResultStore(str(tmp_path / "09_RUNS" / "p1"))
    assert len(st.done("PRE")) >= 40
    assert len(st.done("IS")) <= len(st.done("PRE"))                 # so o que passou na pre-triagem foi aos ticks
    # sem historico M1 suficiente a pre-triagem se desliga sozinha
    cfg["settings"]["prescreen"]["min_days"] = 9999
    logs.clear()
    orchestrator.run_pipeline(str(tmp_path), "p2", cfg, ds=ds, test_mode=True, overrides=ov, log=lambda *x: logs.append(" ".join(map(str, x))), prescreen_base=base)
    assert any("pre-triagem M1 desligada" in l for l in logs)


def test_notifier_never_leaks_token(monkeypatch):
    import notifier
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123456:SEGREDO-ABC")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "-100")
    notifier._last[0] = 0.0      # ultimo envio ha muito tempo: sem espera
    def boom(req, timeout=0):
        raise RuntimeError("falha em https://api.telegram.org/bot123456:SEGREDO-ABC/sendMessage")
    ok, info = notifier.send("oi", _opener=boom)
    assert not ok and "SEGREDO" not in info
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN")
    assert notifier.send("oi")[0] is False


def test_bar_mode_pipeline_is_preliminary_and_exports_nothing(tmp_path):
    import numpy as np
    import bar_store
    from helpers import synthetic_ticks, base_from_ticks
    cfg = copy.deepcopy(config_loader.load_all())
    cfg["settings"]["periods"].update(holdout_months=1, validation_folds=3)
    cfg["settings"]["monte_carlo"]["n_sims"] = 200
    t, b, a = synthetic_ticks(days=300, step_s=5, seed=31)
    base = base_from_ticks(t, b, a, 60)
    base.meta = {"provenance": "real_broker_mt5_candles_M1", "mixed_sources": True}
    os.makedirs(os.path.join(str(tmp_path), "07_MQL5", "APPROVED_EAS"))
    ov = dict(population=60, generations=2, min_trades_screen=10, top_k_validation=10, top_k_vault=4)
    out = orchestrator.run_pipeline(str(tmp_path), "b1", cfg, ds=base, source="master_m1", overrides=ov, quick=False,
                                    log=lambda *x: None)
    assert out["summary"]["tested_in_sample"] >= 60
    assert os.listdir(os.path.join(str(tmp_path), "07_MQL5", "APPROVED_EAS")) == []          # velas nunca exportam EA
    assert all(r["tier"] not in ("A", "B") for r in out["ranking"])
    import json
    man = json.load(open(os.path.join(out["run_dir"], "run_manifest.json")))
    assert any("RESOLUCAO DE VELA" in w for w in man["warnings"]) and any("mistura" in w for w in man["warnings"])
    assert os.path.isdir(os.path.join(out["run_dir"], "reports_PRELIM"))
