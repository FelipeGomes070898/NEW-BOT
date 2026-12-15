import copy
import json
import os
import urllib.request
import bootstrap  # noqa
import config_loader
import dashboard_server
import orchestrator
from helpers import dataset


def test_live_status_and_server(tmp_path):
    cfg = copy.deepcopy(config_loader.load_all())
    cfg["settings"]["periods"].update(holdout_months=1, validation_folds=3)
    cfg["settings"]["monte_carlo"]["n_sims"] = 200
    live = os.path.join(str(tmp_path), "09_RUNS", "d1", "live")
    srv, port = dashboard_server.start(live, port=0)
    port = srv.server_address[1]
    ds = dataset(days=170, step_s=4, seed=11)
    ov = dict(population=40, generations=2, min_trades_screen=15, top_k_validation=10, top_k_vault=3)
    orchestrator.run_pipeline(str(tmp_path), "d1", cfg, ds=ds, test_mode=True, overrides=ov, log=lambda *a: None)
    s = json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/status.json"))
    assert s["finished"] and s["test_mode"] and s["counts"]["tested"] >= 40
    assert "XAU QUANT AI" in urllib.request.urlopen(f"http://127.0.0.1:{port}/").read().decode()
    srv.shutdown()
