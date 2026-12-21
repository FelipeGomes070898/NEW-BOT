"""================================================================================
OTIMIZADOR MT5 — o SEGUNDO caminho de geracao (direto no motor de verdade)
================================================================================
A fabrica em Python (engine.py) procura ESTRUTURAS rapido, em velas, e o juiz
(factory/mt5_judge.py) da a palavra final. Este modulo faz o caminho inverso
e complementar: pega UM EA-modelo parametrizado e procura os PARAMETROS
exatos DENTRO do Strategy Tester do MT5, em modo de otimizacao genetica —
o motor onde o robo vai viver, com cada tick baseado em ticks reais da HFM.

DISCIPLINA ANTI-OVERFIT (obrigatoria, espelhando a da fabrica):
  1) A otimizacao roda SO no periodo de OTIMIZACAO
     (config: MT5_OPT_FROM -> MT5_OPT_TO, padrao 2022-2025). E o unico
     periodo que a busca enxerga.
  2) Os melhores passes sao RE-testados um a um, em teste unico (sem
     otimizar), no periodo de VALIDACAO (MT5_OPT_VALID_FROM -> _TO,
     padrao 2026), INTOCADO pela busca, e julgados pelo MESMO portao do
     juiz (config MT5_GATE_*: lucro > 0, PF >= 1,20, DD <= 30%,
     >= 100 operacoes, nenhum mes > 50% do lucro).
  3) So o passe que TAMBEM passa na validacao e gravado como candidato em
     factory/aprovados/mt5_otimizados.jsonl, rotulado
     origem_geracao="otimizador_mt5". Nada pula a validacao: otimizar
     direto no periodo de validacao = teste invalido.
  4) Juiz e otimizador dividem a MESMA trava de processo unico do
     mt5_judge: nunca rodam ao mesmo tempo (disputariam o mesmo MT5).
  5) Credenciais: as mesmas regras do juiz — Secrets/env apenas, o .ini
     com a senha e apagado depois de cada rodada.

MODELO INICIAL: gerado pelo factory/export_mq5.py a partir da familia
ema_cross da fabrica (cruzamento de medias moveis): o EA gerado ja expoe
os numeros da estrategia como parametros de entrada (InpA/InpB = periodos
das EMAs, InpTpAtr/InpSlAtr = alvo/stop em ATR), e sao esses inputs que a
otimizacao varre. Outros modelos: qualquer .mq5 parametrizado + um dict de
faixas {input: (inicio, passo, fim)} no formato do .set de otimizacao.

LIMITES HONESTOS: otimizacao genetica em ano de ticks reais via Wine e
LENTA (ordem de grandeza: dezenas de minutos a horas, conforme as faixas)
e a sessao do Colab tem vida util de horas — faixas pequenas por rodada.
O resultado e um CANDIDATO rotulado, nao uma aprovacao: o caminho dele
depois e o mesmo de qualquer robo (demo 4-8 semanas antes de conta real).

Uso no notebook: celula 13 em factory/mt5_cells.md.
Uso por linha de comando:  python mt5_optimizer.py
================================================================================="""
import json, os, re, shutil, sys, tempfile
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path: sys.path.insert(0, HERE)
import config as fabconfig
import mt5_judge as J

CFG = J.CFG
OTIMIZADOS_LOG = os.path.join(J.APROVADOS_DIR, "mt5_otimizados.jsonl")
WORK_DIR = os.path.join(tempfile.gettempdir(), "mt5_optimizer_work")

# ------------------------------------------------------------------ modelo inicial
# spec no formato da fabrica (engine.rand_spec): familia ema_cross, sem
# grade, sem segundo gatilho, sem gestor do dia — o export_mq5.gen transforma
# os numeros em inputs do EA (InpA=12, InpB=48, InpTpAtr=2.0, InpSlAtr=1.0).
TEMPLATE_RID = 900001
SPEC_TEMPLATE = dict(fam="ema_cross", p=dict(a=12, b=48), filters=[], tp=2.0, sl=1.0)
# faixas de otimizacao PEQUENAS de proposito (rodada de fumaca): {input: (inicio, passo, fim)}
RANGES_TEMPLATE = {
    "InpA": (6, 2, 24),          # periodo da EMA rapida
    "InpB": (30, 6, 120),        # periodo da EMA lenta (o testador nao sabe que B > A: quem julga e a validacao)
    "InpTpAtr": (0.75, 0.25, 3.0),   # alvo em x ATR
    "InpSlAtr": (0.75, 0.25, 2.5),   # stop em x ATR
}
FIXOS_TEMPLATE = {"InpLot": 0.01}


def log(msg):
    print("[MT5-OPT] " + str(msg), flush=True)


def _fmt(v):
    if isinstance(v, bool): return "true" if v else "false"
    if isinstance(v, (int,)): return str(v)
    f = float(v)
    return str(int(f)) if f == int(f) else ("%f" % f).rstrip("0").rstrip(".")


# ------------------------------------------------------------------ modelo e .set
def gerar_template(spec=None, rid=TEMPLATE_RID):
    """gera o EA-modelo pelo export_mq5 da fabrica e devolve (nome, cand_base).
    O cand_base segue o formato de stage_zip (nome/mq5/includes/origem) para
    reusar o stage_to_terminal do juiz; o .set e preenchido por quem chama."""
    import export_mq5
    spec = spec or SPEC_TEMPLATE
    for sub in ("Experts", "Include"): os.makedirs(os.path.join(export_mq5.MT5, sub), exist_ok=True)
    open(os.path.join(export_mq5.MT5, "Include", "FactoryCore.mqh"), "w", encoding="utf-8-sig").write(export_mq5.CORE)
    open(os.path.join(export_mq5.MT5, "Include", "FactoryExtra.mqh"), "w", encoding="utf-8-sig").write(export_mq5.EXTRA)
    nome = export_mq5.gen(spec, rid, "MODELO DO OTIMIZADOR MT5 — parametros varridos no Strategy Tester; ver mt5_optimizer.py")
    mq5 = os.path.join(export_mq5.MT5, "Experts", nome + ".mq5")
    includes = [os.path.join(export_mq5.MT5, "Include", f) for f in ("FactoryCore.mqh", "FactoryExtra.mqh")]
    return nome, dict(nome=nome, mq5=mq5, set=None, includes=includes, origem=os.path.abspath(__file__))


def set_otimizacao(ranges, fixos=None):
    """texto do .set de OTIMIZACAO: parametro varrido vira
    nome=padrao||inicio||passo||fim||Y ; fixo vira nome=valor"""
    linhas = ["; gerado por mt5_optimizer.py — faixas de otimizacao (inicio||passo||fim)"]
    for nome, (ini, passo, fim) in ranges.items():
        linhas.append(f"{nome}={_fmt(ini)}||{_fmt(ini)}||{_fmt(passo)}||{_fmt(fim)}||Y")
    for nome, v in (fixos or {}).items():
        linhas.append(f"{nome}={_fmt(v)}")
    return "\n".join(linhas) + "\n"


def set_concreto(valores):
    """texto do .set de TESTE UNICO com os valores exatos de um passe"""
    linhas = ["; gerado por mt5_optimizer.py — valores exatos de um passe da otimizacao"]
    for nome, v in valores.items():
        linhas.append(f"{nome}={_fmt(v) if not isinstance(v, str) else v}")
    return "\n".join(linhas) + "\n"


def _gravar_set(texto, nome_arq):
    os.makedirs(WORK_DIR, exist_ok=True)
    p = os.path.join(WORK_DIR, nome_arq)
    with open(p, "w", encoding="utf-8") as f: f.write(texto)
    return p


# ------------------------------------------------------------------ rodada de otimizacao
def write_opt_ini(nome, sec):
    """o .ini do testador em modo OTIMIZACAO GENETICA, so no periodo de
    otimizacao da config. A senha vai SO neste arquivo, apagado no fim."""
    rel = nome + "_opt"
    ini = os.path.join(J.MT5_DIR, "optimizer_tester.ini")
    linhas = ["[Tester]",
              "Expert=" + nome + ".ex5",
              "ExpertParameters=" + nome + ".set",
              "Symbol=" + str(CFG["mt5_symbol"]),
              "Period=" + str(CFG["mt5_timeframe"]),
              "Model=4",
              "FromDate=" + str(CFG["mt5_opt_from"]),
              "ToDate=" + str(CFG["mt5_opt_to"]),
              "ForwardMode=0",
              "Deposit=" + str(int(float(CFG["mt5_deposit"]))),
              "Currency=" + str(CFG["mt5_currency"]),
              "Leverage=" + str(CFG["mt5_leverage"]),
              "ExecutionMode=0",
              "Optimization=2",
              "OptimizationCriterion=" + str(int(CFG["mt5_opt_criterion"])),
              "Report=" + rel,
              "ReplaceReport=1",
              "ShutdownTerminal=1",
              "Login=" + str(sec["MT5_LOGIN"]),
              "Password=" + str(sec["MT5_PASSWORD"]),
              "Server=" + str(sec["MT5_SERVER"]),
              ""]
    with open(ini, "w", encoding="utf-8") as f: f.write("\n".join(linhas))
    return ini, rel


def run_optimization(nome, sec):
    """roda a otimizacao genetica headless e devolve o caminho do relatorio
    de passes (XML/HTML do testador), copiado para mt5_reports/"""
    ini, rel = write_opt_ini(nome, sec)
    try:
        for ext in (".xml", ".htm", ".html"):
            antigo = os.path.join(J.MT5_DIR, rel + ext)
            if os.path.exists(antigo): os.remove(antigo)
        log("otimizando " + nome + " (" + str(CFG["mt5_opt_from"]) + " a " + str(CFG["mt5_opt_to"]) +
            ", genetico, criterio " + str(CFG["mt5_opt_criterion"]) + "; pode levar muito tempo)...")
        rc, _out = J._run([J._wine_exe("wine"), J.TERMINAL, "/portable", "/config:optimizer_tester.ini"],
                          timeout=int(fabconfig.MT5_OPT_TIMEOUT_MIN) * 60, env=J.wine_env(), cwd=J.MT5_DIR)
        J._kill_wine()
        for ext in (".xml", ".htm", ".html"):
            achado = os.path.join(J.MT5_DIR, rel + ext)
            if os.path.exists(achado):
                os.makedirs(J.REPORTS_DIR, exist_ok=True)
                destino = os.path.join(J.REPORTS_DIR, rel + ext)
                shutil.copy(achado, destino)
                log("relatorio da otimizacao: " + destino)
                return destino
        raise RuntimeError("a otimizacao terminou (rc=" + str(rc) + ") sem gerar o relatorio " + rel +
                           ".xml — causas provaveis: login nao autenticou, simbolo " + str(CFG["mt5_symbol"]) +
                           " nao existe nesse servidor, ou nenhum passe completou no periodo.")
    finally:
        try: os.remove(ini)          # o .ini carrega a senha: nunca fica no disco
        except OSError: pass


# ------------------------------------------------------------------ leitura dos passes
# cabecalhos do relatorio de otimizacao (EN e PT-BR) -> chave interna
_COLS = {"passe": ("pass", "passe"), "resultado": ("result", "resultado"), "lucro": ("profit", "lucro"),
         "pf": ("profit factor", "fator de lucro"), "payoff": ("expected payoff", "payoff esperado", "resultado esperado"),
         "recovery": ("recovery factor", "fator de recuperação", "fator de recuperacao"),
         "sharpe": ("sharpe",), "dd_pct": ("drawdown %", "rebaixamento %", "drawdown", "rebaixamento"),
         "trades": ("trades", "negócios", "negocios", "operações", "operacoes")}


_ALIAS_ORD = sorted(((a, k) for k, aliases in _COLS.items() for a in aliases), key=lambda t: -len(t[0]))


def _col_key(header):
    h = re.sub(r"\s+", " ", header.strip().lower())
    for alias, k in _ALIAS_ORD:      # alias mais longo primeiro: "profit factor" vence "profit"
        if alias in h: return k
    return None


def parse_opt_report(caminho):
    """le o relatorio de otimizacao (XML/HTML do testador) e devolve a lista
    de passes: {passe, lucro, pf, trades, dd_pct, ..., params={Inp*: valor}}.
    Tolerante a formato (tr/td do HTML e Row/Cell/Data do XML): se nao achar
    a linha de cabecalho com 'Pass', devolve []."""
    with open(caminho, "rb") as f: bruto = f.read()
    txt = None
    for enc in ("utf-16", "utf-8", "cp1252"):
        try: txt = bruto.decode(enc); break
        except (UnicodeDecodeError, UnicodeError): continue
    if txt is None: return []
    txt = re.sub(r"<!--.*?-->", " ", txt, flags=re.S)
    linhas = re.findall(r"<(?:tr|Row)\b[^>]*>(.*?)</(?:tr|Row)>", txt, flags=re.S | re.I)
    celulas = []
    for ln in linhas:
        cs = re.findall(r"<(?:td|th|Cell)\b[^>]*>(.*?)</(?:td|th|Cell)>", ln, flags=re.S | re.I)
        vals = []
        for c in cs:
            d = re.search(r"<Data[^>]*>(.*?)</Data>", c, flags=re.S | re.I)
            bruto_c = d.group(1) if d else c
            vals.append(re.sub(r"<[^>]+>", "", bruto_c).replace("&nbsp;", " ").strip())
        if vals: celulas.append(vals)
    cab, idx_cab = None, -1
    for i, vals in enumerate(celulas):
        chaves = [_col_key(v) for v in vals]
        if "passe" in chaves and ("pf" in chaves or "lucro" in chaves):
            cab, idx_cab = vals, i; break
    if cab is None: return []
    chaves = [_col_key(v) for v in cab]
    passes = []
    for vals in celulas[idx_cab + 1:]:
        if len(vals) < 2: continue
        p, params = {}, {}
        for j, v in enumerate(vals):
            if j >= len(cab): break
            chave = chaves[j]
            if chave: p[chave] = J._num(v)
            elif cab[j].strip().startswith("Inp"): params[cab[j].strip()] = J._num(v) if J._num(v) is not None else v
        if p.get("passe") is not None: p["params"] = params; passes.append(p)
    return passes


def rank_passes(passes):
    """ordena os passes pelas metricas do portao (PF, depois lucro) e mantem
    so quem tem operacoes suficientes JA no periodo de otimizacao (o minimo
    do portao) — passe com meia duzia de trades nao vai nem para a validacao."""
    min_trades = float(CFG["mt5_gate_trades_min"])
    ok = [p for p in passes if (p.get("trades") or 0) >= min_trades]
    return sorted(ok, key=lambda p: ((p.get("pf") or 0), (p.get("lucro") or 0)), reverse=True)


# ------------------------------------------------------------------ validacao (teste unico, periodo intocado)
def validar_passe(cand, passe, sec):
    """roda UM passe no periodo de VALIDACAO pelo pipeline do juiz (mesmo
    stage/compila/testador/parse/portao) e devolve o registro do resultado.
    NAO grava nada: quem decide gravar e otimizar(), e so para APROVADO_MT5."""
    nome = cand["nome"]
    valores = {k: v for k, v in (passe.get("params") or {}).items() if str(k).startswith("Inp")}
    if not valores: raise RuntimeError("o passe nao trouxe parametros Inp* no relatorio de otimizacao")
    c2 = dict(cand); c2["set"] = _gravar_set(set_concreto(valores), nome + "_validacao.set")
    J.stage_to_terminal(c2)
    rec = dict(ts=datetime.now().strftime("%Y-%m-%d %H:%M:%S"), robo=nome, origem_geracao="otimizador_mt5",
               passe_otimizacao={k: passe.get(k) for k in ("passe", "resultado", "lucro", "pf", "trades", "dd_pct")},
               parametros=valores,
               periodo_otimizacao=str(CFG["mt5_opt_from"]) + " a " + str(CFG["mt5_opt_to"]),
               periodo_validacao=str(CFG["mt5_opt_valid_from"]) + " a " + str(CFG["mt5_opt_valid_to"]),
               simbolo=CFG["mt5_symbol"], timeframe=CFG["mt5_timeframe"])
    try:
        rel = J.run_tester(nome, sec, de=CFG["mt5_opt_valid_from"], ate=CFG["mt5_opt_valid_to"])
        m = J.parse_report(rel)
        rec.update(lucro=m["lucro"], pf=m["pf"], dd_pct=m["dd_pct"], trades=m["trades"],
                   maior_mes_pct=m["maior_mes_pct"], relatorio=os.path.basename(rel))
        ok, motivos = J.apply_gate(m)
        rec.update(portao=dict(lucro_min=CFG["mt5_gate_profit_min"], pf_min=CFG["mt5_gate_pf_min"],
                               dd_max_pct=CFG["mt5_gate_dd_max_pct"], trades_min=CFG["mt5_gate_trades_min"],
                               mes_max_pct=CFG["mt5_gate_month_max_pct"]), motivos=motivos,
                   veredito="APROVADO_MT5" if ok else "REPROVADO_MT5")
    except Exception as e:
        rec.update(veredito="ERRO_MT5", erro=str(e))
    log(nome + " passe " + str(passe.get("passe")) + " na validacao: " + rec["veredito"] +
        (" — " + "; ".join(rec.get("motivos") or []) if rec.get("motivos") else ""))
    return rec


def _append_otimizado(rec):
    os.makedirs(J.APROVADOS_DIR, exist_ok=True)
    with open(OTIMIZADOS_LOG, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


# ------------------------------------------------------------------ fluxo principal
def otimizar(spec=None, ranges=None, fixos=None, top=None):
    """roda o caminho completo: gera o modelo -> otimiza no MT5 (periodo de
    otimizacao) -> valida os melhores no periodo intocado -> grava SO os
    aprovados na validacao em mt5_otimizados.jsonl. Um processo por vez,
    na mesma trava do juiz."""
    fd = J._try_acquire_judge_lock()
    if fd is None:
        log("o juiz/otimizador MT5 ja esta rodando — otimizacao pulada (um processo por vez).")
        return []
    try:
        return _otimizar_locked(spec, ranges, fixos, top)
    finally:
        J._release_judge_lock(fd)


def _otimizar_locked(spec, ranges, fixos, top):
    try:
        J.prepare_environment()
        try:
            sec = J.get_credentials()
        except J.CredenciaisAusentes as e:
            J._set_status("erro")
            print(str(e)); return []
        J.warmup_login(sec)
        nome, cand = gerar_template(spec)
        log("modelo: " + nome + " (familia " + str((spec or SPEC_TEMPLATE).get("fam")) + ", de export_mq5)")
        cand["set"] = _gravar_set(set_otimizacao(ranges or RANGES_TEMPLATE, fixos if fixos is not None else FIXOS_TEMPLATE),
                                  nome + "_otimizacao.set")
        J.stage_to_terminal(cand)
        if not J.compile_ea(nome):
            J._set_status("erro")
            log(nome + ": a compilacao do modelo falhou — otimizacao abortada (veja o log do MetaEditor).")
            return []
        J._set_status("julgando", robo_atual=nome, etapa="testando")
        rel = run_optimization(nome, sec)
        passes = parse_opt_report(rel)
        log("passes lidos do relatorio: " + str(len(passes)))
        ranked = rank_passes(passes)
        log("passes com operacoes suficientes p/ validar: " + str(len(ranked)))
        n = int(top or CFG["mt5_opt_validar_top"])
        resultados = []
        for passe in ranked[:n]:
            rec = validar_passe(cand, passe, sec)
            resultados.append(rec)
            if rec["veredito"] == "APROVADO_MT5":
                _append_otimizado(rec)
                log("CANDIDATO GRAVADO em mt5_otimizados.jsonl: " + nome + " passe " + str(passe.get("passe")))
        J.save_prefix()
        J._set_status("aguardando")
        aprov = sum(1 for r in resultados if r["veredito"] == "APROVADO_MT5")
        log("fim: " + str(len(resultados)) + " validados, " + str(aprov) + " candidato(s) do otimizador.")
        return resultados
    except Exception:
        J._set_status("erro")
        raise


# aliases no estilo das celulas do notebook
otimizar_mt5 = otimizar

if __name__ == "__main__":
    otimizar()
