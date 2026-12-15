"""Analisador: transforma metricas em diagnosticos legiveis e monta prompts em LOTE para uma IA externa
(opcional). A IA propoe hipoteses; quem aprova sao as regras estatisticas do ranking."""
import json
import bootstrap  # noqa


def diagnose(m):
    d = []
    if m.get("n_trades", 0) < 60:
        d.append("poucas operacoes: estatistica fraca")
    if m.get("pf", 0) < 1.0:
        d.append("perde dinheiro apos custos")
    if m.get("win_rate", 0) > 0.7 and m.get("pf", 0) < 1.2:
        d.append("taxa de acerto alta com payoff ruim: perdas grandes comprimem o lucro")
    if m.get("max_dd_pct", 0) > 30:
        d.append("drawdown elevado para conta de US$ 1.000")
    if m.get("skipped_lot", 0) > 0.2 * max(m.get("n_trades", 1), 1):
        d.append("muitas entradas puladas: stop largo demais para o lote minimo e o risco configurado")
    if m.get("worst_day", 0) < -0.1 * 1000:
        d.append("pior dia acima de 10% do capital")
    return d or ["sem alertas automaticos"]


def build_llm_batch_prompt(top_records, rejected_summaries, n_new=20):
    """Prompt unico para um LOTE de estrategias (nao chama API por backtest). Retorna string.
    Espere JSON de volta com genomas compativeis com strategy_spec.PARAM_SPACE."""
    from strategy_spec import PARAM_SPACE, EXIT_SPACE, SESSIONS, TFS, MAX_HOLD
    payload = {
        "espaco_de_busca": {k: {p: list(v[:2]) for p, v in s.items()} for k, s in PARAM_SPACE.items()},
        "saidas": {k: list(v[:2]) for k, v in EXIT_SPACE.items()}, "sessoes_utc": SESSIONS, "tfs": TFS,
        "max_hold": MAX_HOLD,
        "melhores": [{"genoma": r["genome"], "in_sample": {k: r["is"].get(k) for k in ("pf", "net", "n_trades")}}
                     for r in top_records[:10]],
        "falhas_comuns": rejected_summaries[:10],
    }
    return ("Voce e um pesquisador quantitativo de XAUUSD. Com base nos resultados IN-SAMPLE abaixo, proponha "
            f"{n_new} novos genomas (JSON lista) com hipotese curta para cada um. Use apenas parametros dentro do "
            "espaco de busca. Nao use nem peça dados fora da amostra.\n" + json.dumps(payload, ensure_ascii=False))


def parse_llm_genomes(text):
    from strategy_spec import Genome, repair, PARAM_SPACE
    out = []
    try:
        arr = json.loads(text[text.index("["): text.rindex("]") + 1])
    except Exception:
        return out
    for d in arr:
        try:
            if d.get("family") in PARAM_SPACE:
                g = repair(Genome(family=d["family"], tf=d["tf"], p=d["p"], sl_atr=float(d["sl_atr"]),
                                  tp_rr=float(d["tp_rr"]), atr_n=int(d["atr_n"]), max_hold=int(d["max_hold"]),
                                  session=int(d["session"]), meta={"origin": "llm", "hypothesis": d.get("hypothesis", "")}))
                out.append(g)
        except Exception:
            continue
    return out
