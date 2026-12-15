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
