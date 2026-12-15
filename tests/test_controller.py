import copy
import json
import time
import urllib.request
import bootstrap  # noqa
import config_loader
import controller as ctl_mod
import dashboard_server
from helpers import dataset


def _post(port, path, body, hdr=True):
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", json.dumps(body).encode(),
                                 {"Content-Type": "application/json", **({"X-XQ": "1"} if hdr else {})})
    return json.load(urllib.request.urlopen(req))


def test_panel_controller_start_and_stop(tmp_path):
    cfg = copy.deepcopy(config_loader.load_all())
    cfg["settings"]["parallel"]["max_workers"] = 1
    ds = dataset(days=170, step_s=4, seed=11)
    c = ctl_mod.Controller(str(tmp_path), cfg, ds_loader=lambda s: ds, test_mode=True)
    srv, port = dashboard_server.start(None, 0, c)
    g = lambda p: json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}{p}"))  # noqa
    inv = g("/api/inventory")
    assert inv["sources"][0]["ticks"] == len(ds.t)
    pv = _post(port, "/api/preview", dict(date_from="2024-01-01", date_to="2024-06-20", is_frac=0.6, folds=3,
                                          holdout_months=1, embargo_days=2))
    assert [p["name"] for p in pv] == ["IS", "F1", "F2", "F3", "VAULT"]
    # POST sem cabecalho e recusado
    try:
        _post(port, "/api/start", {}, hdr=False)
        assert False
    except urllib.error.HTTPError as e:
        assert e.code == 403
    assert g("/status.json")["idle"] is True
    p = dict(source="test", date_from="2024-01-01", date_to="2024-06-20", is_frac=0.6, folds=3, holdout_months=1,
             embargo_days=2, preset="rapido", quick=True)
    p["population"] = 30
    assert _post(port, "/api/start", p)["ok"]
    for _ in range(300):
        j = g("/api/job")
        if j["state"] != "running":
            break
        time.sleep(0.2)
    assert j["state"] == "done", j
    st = g("/status.json")
    assert st["finished"] and st["counts"]["tested"] >= 30
    # segundo teste e parado no meio
    p["population"] = 400
    assert _post(port, "/api/start", p)["ok"]
    time.sleep(0.6)
    _post(port, "/api/stop", {})
    for _ in range(300):
        j = g("/api/job")
        if j["state"] != "running":
            break
        time.sleep(0.2)
    assert j["state"] == "stopped", j
    srv.shutdown()
