import json
import os
import copy
import bootstrap  # noqa
import ai_duo
import strategy_spec as ss
import config_loader
import orchestrator
from helpers import dataset

SPACE_OK = {"family": "breakout", "tf": "M15", "p": {"n": 33, "ema_t": 100}, "sl_atr": 2.1, "tp_rr": 1.9, "atr_n": 14,
            "max_hold": 20, "session": 1, "hypothesis": "rompimento na sessao europeia"}


class FakeHttp:
    """Simula Anthropic e Gemini. Registra as chamadas para conferir o que as IAs veem."""
    def __init__(self):
        self.calls = []

    def post(self, url, headers, body, timeout):
        self.calls.append((url, headers, body))
        user = body["messages"][0]["content"] if "messages" in body else body["contents"][0]["parts"][0]["text"]
        who = "claude" if "anthropic" in url else "gemini"
        if "propostas" in user:     # revisao: Gemini veta o indice 0 do Claude
            rev = [{"i": 0, "verdict": "drop" if who == "gemini" else "keep", "reason": "ajuste fino demais"}]
            payload = {"reviews": rev}
        elif "finalistas" in user:
            payload = {"pareceres": [{"hash": "x", "faixa": "A", "analise": "ok", "riscos": ["r"], "checar_no_mt5": ["c"]}], "geral": "g"}
        elif "ping" in user:
            payload = {"ok": True}
        else:
            gens = [dict(SPACE_OK, p={"n": 30 + 5 * i + (1 if who == "gemini" else 0), "ema_t": 100}) for i in range(4)]
            gens.append({"family": "inexistente"})          # invalido
            gens.append(dict(SPACE_OK, p={"n": 9999, "ema_t": -5}))   # fora da faixa -> ajustado
            payload = {"genomes": gens, "ideas": ["nova familia X"]}
        text = json.dumps(payload)
        if who == "claude":
            return {"content": [{"type": "text", "text": text}], "usage": {"input_tokens": 10, "output_tokens": 5}}
        return {"candidates": [{"content": {"parts": [{"text": "pensando", "thought": True}, {"text": text}]}}],
                "usageMetadata": {"promptTokenCount": 7, "candidatesTokenCount": 3}}

    def get(self, url, headers, timeout):
        return {"models": [
            {"name": "models/gemini-2.5-pro", "supportedGenerationMethods": ["generateContent"]},
            {"name": "models/gemini-4-neon", "supportedGenerationMethods": ["generateContent"]},
            {"name": "models/gemini-4-pro-preview", "supportedGenerationMethods": ["generateContent"]},
            {"name": "models/gemini-4-flash", "supportedGenerationMethods": ["generateContent"]},
            {"name": "models/gemini-4-pro-image", "supportedGenerationMethods": ["generateContent"]},
            {"name": "models/gemini-embedding-001", "supportedGenerationMethods": ["embedContent"]}]}


def test_rank_picks_highest_version_and_tier_and_skips_media():
    models = FakeHttp().get("", {}, 0)["models"]
    r = ai_duo.rank_gemini(models)
    assert r[0] == "gemini-4-pro-preview" and "gemini-4-pro-image" not in r and "gemini-embedding-001" not in r
    assert r[-1] == "gemini-2.5-pro"


def test_sanitize_clamps_and_rejects():
    g = ai_duo.sanitize_genome(dict(SPACE_OK, p={"n": 9999, "ema_t": -5}), "claude")
    assert g.p["n"] == 100 and g.p["ema_t"] == 0 and g.meta["origin"] == "claude"
    import pytest
    with pytest.raises(ValueError):
        ai_duo.sanitize_genome({"family": "x"}, "claude")


def test_duo_propose_cross_review_and_privacy(tmp_path):
    http = FakeHttp()
    env = {"ANTHROPIC_API_KEY": "k1", "GEMINI_API_KEY": "k2"}
    ai_cfg = config_loader.load_all()["settings"]["ai"]
    duo = ai_duo.AIDuo.from_env(ai_cfg, str(tmp_path), None, env=env, http=http)
    assert [a.name for a in duo.ais] == ["claude", "gemini"] and duo.ais[1].model == "gemini-4-pro-preview"
    assert duo.ais[0].model == "claude-sonnet-5-5"
    out = duo.propose(0, {"n_testados": 0}, set())
    origins = [g.meta["origin"] for g in out]
    assert "claude" in origins and "gemini" in origins
    assert duo.stats["claude"]["vetoed"] == 1 and duo.stats["gemini"]["vetoed"] == 0   # so o Gemini vetou
    assert duo.stats["claude"]["invalid"] == 1 and duo.ideas
    # retomada: nao chama de novo
    n = len(http.calls)
    out2 = duo.propose(0, {"n_testados": 0}, set())
    assert len(http.calls) == n and len(out2) == len(out)
    # a chave nunca vai no corpo/prompt; so em cabecalhos
    assert all("k1" not in json.dumps(c[2]) and "k2" not in json.dumps(c[2]) for c in http.calls)


def test_one_ai_missing_key_still_works(tmp_path):
    duo = ai_duo.AIDuo.from_env(config_loader.load_all()["settings"]["ai"], str(tmp_path), None,
                                env={"ANTHROPIC_API_KEY": "k1"}, http=FakeHttp())
    assert [a.name for a in duo.ais] == ["claude"]
    assert duo.propose(0, {}, set())


def test_pipeline_with_ai_duo_never_sends_vault_data(tmp_path):
    http = FakeHttp()
    cfg = copy.deepcopy(config_loader.load_all())
    cfg["settings"]["periods"].update(holdout_months=1, validation_folds=3)
    cfg["settings"]["monte_carlo"]["n_sims"] = 200
    duo = ai_duo.AIDuo.from_env(cfg["settings"]["ai"], None, None, env={"ANTHROPIC_API_KEY": "a", "GEMINI_API_KEY": "b"}, http=http)
    ds = dataset(days=170, step_s=4, seed=11, structure=True)
    ov = dict(population=40, generations=2, min_trades_screen=15, top_k_validation=10, top_k_vault=3)
    out = orchestrator.run_pipeline(str(tmp_path), "ai1", cfg, ds=ds, test_mode=True, overrides=ov, ai_duo=duo, log=lambda *a: None)
    sent = " ".join(json.dumps(c[2]) for c in http.calls)
    assert "VAULT" not in sent and "cofre" not in sent.split("resultados_in_sample")[0].replace("Nao ha dados de validacao/teste final", "")
    assert "pareceres" in sent or "finalistas" in sent          # parecer pos-execucao foi pedido
    assert duo.stats["claude"]["accepted"] > 0
    rpt = os.path.join(out["run_dir"], "reports_TEST")
    assert any(f.startswith("parecer_ia_") for f in os.listdir(rpt)) or out["summary"]["finalists"] == 0
