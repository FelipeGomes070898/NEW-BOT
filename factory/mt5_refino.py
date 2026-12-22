"""================================================================================
REFINO ("AFINAR") NO MT5 — ate 3 tentativas rumo a 70-80% de meses positivos
================================================================================
Ordem do Felipe (2026-12-21): robo que no teste oficial do juiz rende bem
(lucro medio mensal >= 30% do deposito) mas tem assertividade (meses
positivos) abaixo de 70% nao e aprovado nem descartado de cara — ele ganha
ate 3 tentativas de AFINACAO dentro do MT5 para alcancar a faixa de
70-80%, e so entao, se nao chegar, e descartado.

COMO FUNCIONA (factory/mt5_refino.py, chamado pelo mt5_judge logo depois
de cada teste oficial — mesma trava de processo unico, NUNCA em paralelo):
  GATILHO (config.py, secao MT5_REFINO_*):
    lucro medio mensal >= MT5_REFINO_MIN_MES_PCT (30%) do deposito do
    teste E assertividade < MT5_REFINO_ALVO_PCT (70%). Assertividade =
    % de meses com operacao fechada e lucro > 0 (a mesma medida do
    portao). Robo ja com assertividade >= 70% NEM ENTRA aqui: segue o
    caminho normal do portao. Robo abaixo do gatilho de lucro/mes tambem:
    so o portao normal.
  CADA TENTATIVA:
    1) le os parametros atuais do robo (o .set do zip);
    2) roda uma otimizacao genetica ESTREITA em volta deles (faixas de
       +-20-25%, no maximo 4 parametros varridos; o resto fica fixo) com
       a maquinaria do factory/mt5_optimizer.py — NO MESMO PERIODO do
       teste do juiz (e afinacao sobre o teste, nao busca em periodo
       novo);
    3) valida os melhores passes (ate 3) em teste unico no mesmo
       periodo, pelo portao INTEIRO do juiz (apply_gate, ja com a meta
       flexivel: lucro/dia >= US$10 e meses+ >= 60%);
    4) SUCESSO = algum passe com portao inteiro OK + assertividade
       >= 70% + lucro medio mensal >= 30%: o robo vira APROVADO_MT5 com
       refinado=true, o numero da tentativa e os parametros afinados —
       e ganha um zip novo (factory/aprovados/<robo>_refinado.zip) com
       o .set ja trocado pelos parametros vencedores.
    Se nenhum passe vence, a proxima tentativa parte dos parametros do
    melhor passe da anterior (o de maior assertividade) — afinar e
    iterativo.
  DESCARTE: 3 tentativas sem sucesso -> veredito REFINO_DESCARTADO em
  mt5_verdicts.jsonl + a linha final em mt5_refinos.jsonl com o hash do
  zip: o juiz NUNCA recoloca esse robo na fila.
  Cada tentativa (sucesso, sem sucesso ou erro) vira uma linha em
  factory/aprovados/mt5_refinos.jsonl: robo, tentativa, assert_antes,
  assert_depois, lucro_mes_pct, resultado. Enquanto refina, o
  mt5_status.json carrega {"refino": {robo, tentativa, de}} para o
  cartao do juiz no painel mostrar.

LIMITES HONESTOS: cada tentativa e uma otimizacao + ate 3 testes de ano
completo em ticks reais via Wine — pode levar horas; os parametros nao
numericos do .set (textos/booleanos) nao sao varridos nem copiados para
o .set da otimizacao (os EAs da fabrica expoem os numeros como inputs
Inp*, que sao os que importam aqui).
================================================================================="""
import json, os, sys, zipfile
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path: sys.path.insert(0, HERE)
import config as fabconfig
import mt5_judge as J
import mt5_optimizer as O

CFG = J.CFG
REFINOS_LOG = J.REFINOS_LOG
MAX_PASSES_VALIDAR = 3       # passes validados por tentativa
MAX_PARAMS_VARRENDO = 4      # parametros varridos por vez (otimizacao estreita)


def log(msg):
    print("[MT5-REFINO] " + str(msg), flush=True)


def _agora():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _append_refino(rec):
    os.makedirs(J.APROVADOS_DIR, exist_ok=True)
    with open(REFINOS_LOG, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


# ================================================================== medidas do gatilho
def lucro_mes_pct(m):
    """lucro medio MENSAL como % do deposito do teste: lucro total /
    numero de meses (com operacao fechada) / deposito x 100"""
    meses = m.get("n_meses") or len(m.get("por_mes") or {})
    lucro = m.get("lucro"); dep = float(CFG["mt5_deposit"])
    if not meses or lucro is None or not dep: return None
    return round(lucro / meses / dep * 100.0, 2)


def gatilho(rec):
    """devolve (dispara, assertividade, lucro_mes_pct) para um veredito
    oficial recem-gravado"""
    m = rec.get("metricas") or {}
    a = m.get("meses_pos_pct"); lm = lucro_mes_pct(m)
    if a is None or lm is None: return False, a, lm
    return (lm >= float(CFG["mt5_refino_min_mes_pct"]) and a < float(CFG["mt5_refino_alvo_pct"])), a, lm


# ================================================================== parametros do robo
def _ler_params(set_path):
    """le os parametros numericos do .set do robo: {InpX: valor}.
    Aceita o formato simples (InpX=valor) e o de otimizacao
    (InpX=valor||inicio||passo||fim||Y) — vale o primeiro numero."""
    bruto = open(set_path, "rb").read()
    txt = None
    for enc in ("utf-16", "utf-8", "cp1252"):
        try: txt = bruto.decode(enc); break
        except Exception: continue
    params = {}
    if txt is None: return params
    for linha in txt.splitlines():
        linha = linha.strip()
        if not linha or linha.startswith(";") or "=" not in linha: continue
        nome, val = linha.split("=", 1)
        v = J._num(val.split("||")[0])
        if v is not None: params[nome.strip()] = v
    return params


def _faixas(params):
    """monta (varridos, fixos) para a otimizacao estreita: ate
    MAX_PARAMS_VARRENDO parametros numericos ganham faixa de +-20-25% em
    volta do valor atual; InpLot e todo o resto ficam FIXOS no valor atual
    (o .set da otimizacao carrega todos, senao o EA usaria os defaults)."""
    varridos, fixos = {}, {}
    for nome, v in params.items():
        if nome.lower() == "inplot" or v == 0 or len(varridos) >= MAX_PARAMS_VARRENDO:
            fixos[nome] = v; continue
        if float(v) == int(v) and abs(v) >= 2:                    # periodo/contagem: faixa inteira
            ini = max(1, int(round(v * 0.8))); fim = int(round(v * 1.25))
            passo = max(1, int(round(abs(v) * 0.1)))
            if fim <= ini: fim = ini + passo
            varridos[nome] = (ini, passo, fim)
        else:                                                     # multiplicador/ATR: faixa continua
            a, b = v * 0.8, v * 1.2
            ini, fim = round(min(a, b), 4), round(max(a, b), 4)
            passo = round(abs(v) * 0.1, 4) or 0.05
            if fim <= ini: fim = round(ini + passo, 4)
            varridos[nome] = (ini, passo, fim)
    return varridos, fixos


# ================================================================== uma tentativa
def _tentativa(cand, params, sec):
    """otimiza estreito em volta de `params` NO PERIODO DO JUIZ e valida os
    melhores passes no mesmo periodo. Devolve [{params, metricas, portao,
    portao_ok, assertividade, lucro_mes_pct, relatorio}]."""
    nome = cand["nome"]
    varridos, fixos = _faixas(params)
    if not varridos:
        log(nome + ": nenhum parametro numerico varrivel no .set — tentativa impossivel.")
        return []
    c2 = dict(cand)
    c2["set"] = O._gravar_set(O.set_otimizacao(varridos, fixos), nome + "_refino.set")
    J.stage_to_terminal(c2)
    J.compile_ea(nome)
    salvo = {k: CFG[k] for k in ("mt5_opt_from", "mt5_opt_to")}     # a otimizacao do refino enxerga o periodo do JUIZ
    CFG["mt5_opt_from"] = CFG["mt5_from"]; CFG["mt5_opt_to"] = CFG["mt5_to"]
    try:
        rel = O.run_optimization(nome, sec)
    finally:
        CFG.update(salvo)
    passes = O.rank_passes(O.parse_opt_report(rel))
    log(nome + ": refino — " + str(len(passes)) + " passes com operacoes suficientes; validando ate " + str(MAX_PASSES_VALIDAR) + ".")
    resultados = []
    for passe in passes[:MAX_PASSES_VALIDAR]:
        valores = {k: v for k, v in (passe.get("params") or {}).items() if str(k).startswith("Inp")}
        if not valores: continue
        completos = dict(fixos); completos.update(valores)
        c3 = dict(cand)
        c3["set"] = O._gravar_set(O.set_concreto(completos), nome + "_refino_valid.set")
        J.stage_to_terminal(c3)
        rel2 = J.run_tester(nome, sec)                              # periodo do juiz (padrao)
        m = J.parse_report(rel2)
        ok, itens = J.apply_gate(m)
        resultados.append(dict(params=completos, metricas=m, portao=itens, portao_ok=ok,
                               assertividade=m.get("meses_pos_pct"), lucro_mes_pct=lucro_mes_pct(m),
                               relatorio=rel2))
        log(nome + ": passe validado — assertividade " + str(m.get("meses_pos_pct")) +
            "%, lucro/mes " + str(lucro_mes_pct(m)) + "%, portao " + ("OK" if ok else "reprovou"))
    return resultados


def _zip_refinado(cand, params):
    """grava factory/aprovados/<robo>_refinado.zip: o zip original com o
    .set trocado pelos parametros afinados (UTF-16, como a fabrica grava;
    o *_utf8.set irmao vai em UTF-8)."""
    nome = cand["nome"]
    texto = O.set_concreto(params)
    destino = os.path.join(J.APROVADOS_DIR, nome + "_refinado.zip")
    with zipfile.ZipFile(cand["origem"]) as zin, zipfile.ZipFile(destino, "w", zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            dados = zin.read(item.filename)
            base = os.path.basename(item.filename)
            if base.endswith("_utf8.set"): dados = texto.encode("utf-8")
            elif base.endswith(".set"): dados = texto.encode("utf-16")
            zout.writestr(item, dados)
    return destino


def _gravar_aprovado_refinado(rec, cand, sucesso, tentativa):
    """o robo afinado vira APROVADO_MT5: novo veredito em
    mt5_verdicts.jsonl (refinado=true, tentativa, parametros) + o zip com
    o .set afinado ao lado."""
    nome = cand["nome"]
    zip_ref = _zip_refinado(cand, sucesso["params"])
    novo = dict(ts=_agora(), robo=nome, origem=zip_ref, etapa_origem=rec.get("etapa_origem"),
                sha256=J._sha256(zip_ref), simbolo=CFG["mt5_symbol"], timeframe=CFG["mt5_timeframe"],
                periodo=rec.get("periodo"), deposito=CFG["mt5_deposit"], alavancagem=CFG["mt5_leverage"],
                refinado=True, tentativa=tentativa, parametros=sucesso["params"],
                refino_de=rec.get("sha256"), metricas=sucesso["metricas"], portao=sucesso["portao"],
                relatorio=sucesso["relatorio"], veredito="APROVADO_MT5")
    J._append_verdict(novo)
    J._set_status("julgando", robo_atual=nome)
    log(nome + ": APROVADO_MT5 refinado na tentativa " + str(tentativa) + " — assertividade " +
        str(sucesso["assertividade"]) + "%, parametros salvos em " + os.path.basename(zip_ref))
    return novo


# ================================================================== fluxo principal
def talvez_afinar(rec, cand, sec):
    """chamado pelo juiz logo apos um teste oficial (a trava de processo
    unico ja esta com o juiz — o refino roda DENTRO dela, nunca em
    paralelo). Devolve o registro final do refino (APROVADO_MT5 refinado
    ou REFINO_DESCARTADO) ou None quando o gatilho nao dispara."""
    if rec.get("veredito") not in ("APROVADO_MT5", "REPROVADO_MT5"): return None
    dispara, assert0, mes0 = gatilho(rec)
    if not dispara: return None
    nome = cand["nome"]; sha = rec.get("sha256")
    alvo = float(CFG["mt5_refino_alvo_pct"]); min_mes = float(CFG["mt5_refino_min_mes_pct"])
    total = int(CFG["mt5_refino_tentativas"])
    log(nome + ": GATILHO DO REFINO — lucro/mes " + str(mes0) + "% do deposito (>= " + str(min_mes) +
        "%) com assertividade " + str(assert0) + "% (< " + str(alvo) + "%). Ate " + str(total) +
        " tentativas de afinacao mirando 70-80% de meses positivos.")
    params = _ler_params(cand["set"])
    if not params:
        log(nome + ": .set sem parametros numericos legiveis — refino impossivel, vale o veredito original.")
        return None
    assert_atual = assert0
    for n in range(1, total + 1):
        J._set_status("julgando", robo_atual=nome, etapa="refinando",
                      extra={"refino": dict(robo=nome, tentativa=n, de=total)})
        try:
            resultados = _tentativa(cand, params, sec)
        except Exception as e:
            _append_refino(dict(ts=_agora(), robo=nome, sha256=sha, tentativa=n,
                                assert_antes=assert_atual, assert_depois=None, lucro_mes_pct=mes0,
                                resultado="ERRO_MT5", erro=str(e)))
            log(nome + ": tentativa " + str(n) + " do refino deu erro (" + str(e) + ") — segue para a proxima.")
            continue
        melhor = None
        for r in resultados:
            if r["assertividade"] is not None and (melhor is None or r["assertividade"] > melhor["assertividade"]):
                melhor = r
        sucesso = next((r for r in resultados if r["portao_ok"] and (r["assertividade"] or 0) >= alvo
                        and (r["lucro_mes_pct"] or 0) >= min_mes), None)
        if sucesso:
            _append_refino(dict(ts=_agora(), robo=nome, sha256=sha, tentativa=n,
                                assert_antes=assert_atual, assert_depois=sucesso["assertividade"],
                                lucro_mes_pct=sucesso["lucro_mes_pct"], resultado="APROVADO_MT5"))
            return _gravar_aprovado_refinado(rec, cand, sucesso, n)
        depois = melhor["assertividade"] if melhor else assert_atual
        _append_refino(dict(ts=_agora(), robo=nome, sha256=sha, tentativa=n,
                            assert_antes=assert_atual, assert_depois=depois,
                            lucro_mes_pct=(melhor["lucro_mes_pct"] if melhor else mes0),
                            resultado="SEM_SUCESSO"))
        log(nome + ": tentativa " + str(n) + " sem sucesso (melhor assertividade " + str(depois) + "%).")
        if melhor and depois > assert_atual:
            params = melhor["params"]; assert_atual = depois     # a proxima tentativa afina em volta do melhor passe
    desc = dict(ts=_agora(), robo=nome, origem=rec.get("origem"), etapa_origem=rec.get("etapa_origem"),
                sha256=sha, simbolo=CFG["mt5_symbol"], timeframe=CFG["mt5_timeframe"],
                periodo=rec.get("periodo"), deposito=CFG["mt5_deposit"], alavancagem=CFG["mt5_leverage"],
                veredito="REFINO_DESCARTADO",
                motivo=str(total) + " tentativas de refino sem alcancar " + str(alvo) +
                       "% de meses positivos mantendo lucro/mes >= " + str(min_mes) + "% e o portao",
                metricas=rec.get("metricas"))
    J._append_verdict(desc)
    _append_refino(dict(ts=_agora(), robo=nome, sha256=sha, tentativa=total,
                        assert_antes=assert0, assert_depois=assert_atual, lucro_mes_pct=mes0,
                        resultado="REFINO_DESCARTADO"))
    J._set_status("julgando", robo_atual=nome)
    log(nome + ": REFINO_DESCARTADO — " + str(total) + " tentativas sem alcancar o alvo; nunca volta para a fila.")
    return desc


# alias no estilo das celulas do notebook
afinar = talvez_afinar

if __name__ == "__main__":
    print("mt5_refino nao roda sozinho: quem chama e o mt5_judge, logo apos cada teste oficial,")
    print("quando o gatilho de config (MT5_REFINO_*) dispara. Vereditos em mt5_verdicts.jsonl,")
    print("tentativas em mt5_refinos.jsonl (factory/aprovados/).")
