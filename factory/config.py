"""================================================================================
CONFIGURACAO UNICA DA FABRICA — fonte unica de verdade (auditoria 2026-12-21)
================================================================================
Banca, desconto (haircut), custos de execucao, risco e TODOS os portoes de
aprovacao vivem AQUI. engine.py, quality.py, tickcheck.py, server.py,
export_mq5.py e meurobo.py leem daqui — NAO duplique constantes nesses arquivos:
se um numero muda, muda neste arquivo e vale para a fabrica inteira.

CUSTOS — ATENCAO: comissao, swap e slippage abaixo sao ESTIMATIVAS conservadoras
(teto das faixas assumidas no projeto). CONFIRME contra o extrato real da sua
conta HFM (comissao por lote, swap long/short do XAUUSD, spread tipico por
sessao) e atualize AQUI. Como o motor cobra os custos hoje: o spread REAL
gravado nos dados (coluna spread do CSV da HFM) multiplicado por EXEC_STRESS
no estagio CUSTO REAL — o multiplicador existe para cobrir spread + comissao +
swap + slippage com folga, ate os valores reais serem plugados trade a trade.
================================================================================="""
import secrets

# ------------------------------------------------------------------ banca e risco
BANK = 1000.0            # banca padrao (US$) — a do formulario do notebook (BANCA_USD=1000); o painel pode mudar em tempo real
BANKS = [1000]           # bancas da tabela final de lotes
START = 100.0            # menor banca do funil CONTA
LOT_PER_100 = 0.05       # lote maximo por US$100 de banca
LOTS = [0.01, 0.02, 0.03, 0.04, 0.05, 0.06, 0.08, 0.10, 0.12, 0.15, 0.20, 0.25, 0.30, 0.40, 0.50]
LEVERAGE = 100           # alavancagem usada na margem simulada
RISK_PCT = 3.0           # risco maximo planejado por cesta (% da banca)
MAX_DD = 40.0            # drawdown maximo (%) aceito na escolha do lote

# ------------------------------------------------------------------ desconto conservador (politica documentada no README: lucro x0,25, queda x2,5)
HAIRCUT = 0.25           # fracao do lucro simulado que "vale" na meta diaria (o painel/aprimorador usava 0,5 — corrigido p/ 0,25)
DD_MULT = 2.5            # multiplicador pessimista do drawdown ao salvar/aprovar

# ------------------------------------------------------------------ custos de execucao (ESTIMATIVAS — confirmar no extrato real da HFM)
SPREAD_REF_USD = 0.35              # spread de referencia do XAUUSD (US$/oz), teto da faixa tipica 0.25-0.35
COMMISSION_USD_PER_001_RT = 0.07   # comissao ida+volta por 0,01 lote (US$), teto da faixa 0.03-0.07
SWAP_USD_PER_001_NIGHT = -0.02     # swap por noite por 0,01 lote (US$)
SLIPPAGE_USD = 0.05                # escorregamento medio por operacao (US$/oz)
EXEC_STRESS = 5.0                  # multiplicador de custo do estagio CUSTO REAL (spread real x5 cobre os itens acima com folga)

# ------------------------------------------------------------------ portoes de aprovacao (gates)
Q_PF = 1.3               # profit factor minimo (qualidade, ja com custos 5x)
Q_SHARPE = 1.0           # Sharpe diario minimo
Q_TRADES = 200           # operacoes minimas no periodo de desenvolvimento (~10x os ~20 genes de uma spec — auditoria 2026-12-21; era 150)
Q_MONTHS = 0.70          # fracao minima de meses positivos
Q_DAYS = 0.30            # fracao minima de dias positivos (dentro do mes)
Q_FOLDS = 4              # janelas positivas minimas (de 5)
Q_STEP = 0.10            # degrau da escada automatica de dias+
Q_AUTO = 1               # escada automatica de qualidade ligada
MIN_PF = 1.05            # PF minimo em treino/validacao (resultado em R)
MIN_OOS_IS = 0.25        # razao minima validacao/treino
MIN_N_TREINO = 120       # operacoes minimas no treino (funil)
MIN_N_VALID = 60         # operacoes minimas na validacao (funil)
MIN_DAILY = 2.0          # US$/dia minimo (nivel inicial da escada da meta)
# META FLEXIVEL (Felipe, 2026-12-21): a meta diaria NAO e mais um numero exato.
# Bate a meta quem lucra em media >= META_DIA_MIN_USD/dia (a faixa util e
# US$10-30/dia), tem >= MESES_POS_MIN_PCT% dos meses positivos e fecha o
# periodo no positivo. META_DIA_ALVO_USD e o alvo "cheio" que a escada e o
# painel continuam exibindo como referencia (o antigo META_DIARIA_USD).
META_DIA_MIN_USD = 10.0     # piso da meta flexivel: lucro medio minimo (US$/dia, ja com o desconto conservador)
META_DIA_ALVO_USD = 30.0    # alvo exibido (escada/painel) — a meta "cheia" de US$30/dia
MESES_POS_MIN_PCT = 60.0    # assertividade mensal minima da meta flexivel (% de meses positivos; faixa pedida: 60-80%)
META_FINAL = META_DIA_ALVO_USD   # teto da escada automatica da meta (= META_DIA_ALVO_USD)
META_AUTO = 1            # escada automatica da meta ligada
MIN_SAVE_DAILY = 1.0     # US$/dia minimo para salvar como "vale usar"
MAX_SAVE_DD = 30.0       # drawdown maximo (%) ja com DD_MULT para salvar
MIN_ROBUST_DAILY = 0.10  # US$/dia minimo no estagio ROBUSTEZ
MIN_ROBUST_TRADES = 60   # operacoes minimas no estagio ROBUSTEZ

# ------------------------------------------------------------------ trava de cauda p/ grade/martingale (auditoria 2026-12-21)
# Spec com mult > 1.0 ou mais de uma posicao aberta ao mesmo tempo (levels > 1 ou
# unidades lineares) so aprova se, NO LOTE ESCOLHIDO pela tabela de bancas:
TAIL_MAX_WORST_PCT = 10.0    # a pior cesta nao pode perder mais que isto (% da banca)
TAIL_MAX_FLOAT_PCT = 25.0    # o pior flutuante de uma cesta nao pode passar disto (% da banca)

# ------------------------------------------------------------------ juiz final MT5 (PACOTE_VALIDACAO_MT5.md, pre-declarado em 2026-12-21)
# A fabrica inteira e TRIAGEM. Quem passa em todos os portoes acima ainda e so
# CANDIDATO: a aprovacao de verdade e o Strategy Tester do MT5 (cada tick
# baseado em ticks reais da HFM, ano completo), rodado pelo factory/mt5_judge.py
# dentro do proprio Colab (MT5 via Wine). Portao abaixo: TODOS os itens.
MT5_GATE_PROFIT_MIN = 0.0      # lucro liquido no ano tem que ser > este valor (US$)
MT5_GATE_PF_MIN = 1.20         # profit factor minimo no MT5
MT5_GATE_DD_MAX_PCT = 30.0     # drawdown maximo de equity no MT5 (%)
MT5_GATE_TRADES_MIN = 100      # operacoes minimas no ano testado
MT5_GATE_MONTH_MAX_PCT = 50.0  # nenhum mes sozinho pode passar disto (% do lucro total)
MT5_GATE_DIA_MIN_USD = 10.0        # lucro medio por DIA DE CALENDARIO do periodo testado >= isto (US$/dia) — meta flexivel no MT5
MT5_GATE_MESES_POS_MIN_PCT = 60.0  # assertividade: % de meses (com operacao fechada) positivos >= isto
MT5_SYMBOL = "XAUUSD"          # simbolo no servidor HFM (ajuste aqui se a conta usar sufixo, ex.: "XAUUSD.")
MT5_TIMEFRAME = "M5"           # periodo do teste-juiz
MT5_FROM = "2026.01.01"        # ano completo (formato do .ini do testador: AAAA.MM.DD)
MT5_TO = "2026.12.31"
MT5_DEPOSIT = 1000.0           # deposito do teste-juiz (US$) — o mesmo do pacote de validacao
MT5_CURRENCY = "USD"
MT5_LEVERAGE_TXT = "1:100"     # alavancagem do teste-juiz (formato texto do .ini)
MT5_TEST_TIMEOUT_MIN = 180     # tempo maximo de UM teste no MT5 (ano inteiro em ticks reais pode demorar)

# ------------------------------------------------------------------ otimizador MT5 (factory/mt5_optimizer.py)
# SEGUNDO caminho de geracao: em vez de sortear estruturas em Python, otimiza
# os PARAMETROS de um EA-modelo DENTRO do Strategy Tester (modo genetico),
# no motor de verdade, com ticks reais. Disciplina anti-overfit espelhando a
# da fabrica: a otimizacao roda SO no periodo de OTIMIZACAO abaixo; os
# melhores passes sao RE-testados (teste unico, sem otimizar) no periodo de
# VALIDACAO, intocado pela busca, e julgados pelo MESMO portao do juiz
# (MT5_GATE_*). So quem passa na validacao vira candidato em
# factory/aprovados/mt5_otimizados.jsonl. Otimizar direto na validacao =
# teste invalido.
MT5_OPT_FROM = "2022.01.01"        # periodo de OTIMIZACAO (a busca so enxerga isto)
MT5_OPT_TO = "2025.12.31"
MT5_OPT_VALID_FROM = "2026.01.01"  # periodo de VALIDACAO (intocado: so o teste final ve)
MT5_OPT_VALID_TO = "2026.12.31"
MT5_OPT_VALIDAR_TOP = 5            # quantos dos melhores passes vao para a validacao
MT5_OPT_CRITERION = 5              # criterio da otimizacao genetica: 5 = Sharpe max (0=saldo, 1=PF, 2=payoff, 3=DD min, 4=recovery, 6=custom)
MT5_OPT_TIMEOUT_MIN = 240          # tempo maximo da rodada de otimizacao inteira

# ------------------------------------------------------------------ refino ("afinar") no MT5 (factory/mt5_refino.py)
# Robo que no teste oficial do juiz rende em media >= MT5_REFINO_MIN_MES_PCT%
# do deposito POR MES, mas tem assertividade (meses positivos) abaixo do
# alvo, NAO e aprovado nem descartado de cara: ganha ate
# MT5_REFINO_TENTATIVAS tentativas de afinacao (otimizacao estreita em
# volta dos parametros atuais, validada no mesmo periodo pelo portao do
# juiz) mirando a faixa de 70-80% de meses positivos. Alcancou o alvo
# mantendo o lucro/mes e o portao -> APROVADO_MT5 refinado. Falhou nas 3
# -> REFINO_DESCARTADO, nunca volta para a fila.
MT5_REFINO_MIN_MES_PCT = 30.0   # gatilho: lucro medio mensal >= isto (% do deposito do teste)
MT5_REFINO_ALVO_PCT = 70.0      # assertividade alvo do refino (% de meses positivos; faixa 70-80%)
MT5_REFINO_TENTATIVAS = 3       # tentativas de afinacao antes do descarte

# ------------------------------------------------------------------ motor
N_AHEAD = 48             # barras M5 a frente na saida por tempo (48 x 5 min = 4h)

def default_cfg():
    """o dict CFG que o engine usa (o painel pode sobrescrever chaves em tempo real)"""
    return dict(
        lot_per_100=LOT_PER_100, exec_stress=EXEC_STRESS, haircut=HAIRCUT, dd_mult=DD_MULT,
        risk_pct=RISK_PCT, q_pf=Q_PF, q_sharpe=Q_SHARPE, q_trades=Q_TRADES, q_months=Q_MONTHS,
        q_days=Q_DAYS, q_step=Q_STEP, q_auto=Q_AUTO, q_folds=Q_FOLDS,
        min_save_daily=MIN_SAVE_DAILY, max_save_dd=MAX_SAVE_DD, start=START, bank=BANK, banks=list(BANKS),
        lots=list(LOTS), leverage=LEVERAGE, max_dd=MAX_DD, min_daily=MIN_DAILY, meta_final=META_FINAL,
        meta_dia_min=META_DIA_MIN_USD, meta_dia_alvo=META_DIA_ALVO_USD, meses_pos_min_pct=MESES_POS_MIN_PCT,
        meta_auto=META_AUTO, min_robust_daily=MIN_ROBUST_DAILY, min_robust_trades=MIN_ROBUST_TRADES,
        min_n_treino=MIN_N_TREINO, min_n_valid=MIN_N_VALID, min_pf=MIN_PF, min_oos_is=MIN_OOS_IS,
        tail_max_worst_pct=TAIL_MAX_WORST_PCT, tail_max_float_pct=TAIL_MAX_FLOAT_PCT,
        spread_ref=SPREAD_REF_USD, commission_001=COMMISSION_USD_PER_001_RT,
        swap_001_noite=SWAP_USD_PER_001_NIGHT, slippage=SLIPPAGE_USD,
        mt5_gate_profit_min=MT5_GATE_PROFIT_MIN, mt5_gate_pf_min=MT5_GATE_PF_MIN,
        mt5_gate_dd_max_pct=MT5_GATE_DD_MAX_PCT, mt5_gate_trades_min=MT5_GATE_TRADES_MIN,
        mt5_gate_month_max_pct=MT5_GATE_MONTH_MAX_PCT,
        mt5_gate_dia_min=MT5_GATE_DIA_MIN_USD, mt5_gate_meses_pos_min_pct=MT5_GATE_MESES_POS_MIN_PCT,
        mt5_symbol=MT5_SYMBOL,
        mt5_timeframe=MT5_TIMEFRAME, mt5_from=MT5_FROM, mt5_to=MT5_TO,
        mt5_deposit=MT5_DEPOSIT, mt5_currency=MT5_CURRENCY, mt5_leverage=MT5_LEVERAGE_TXT,
        mt5_opt_from=MT5_OPT_FROM, mt5_opt_to=MT5_OPT_TO,
        mt5_opt_valid_from=MT5_OPT_VALID_FROM, mt5_opt_valid_to=MT5_OPT_VALID_TO,
        mt5_opt_validar_top=MT5_OPT_VALIDAR_TOP, mt5_opt_criterion=MT5_OPT_CRITERION,
        mt5_opt_timeout_min=MT5_OPT_TIMEOUT_MIN,
        mt5_refino_min_mes_pct=MT5_REFINO_MIN_MES_PCT, mt5_refino_alvo_pct=MT5_REFINO_ALVO_PCT,
        mt5_refino_tentativas=MT5_REFINO_TENTATIVAS)

def new_session_seed():
    """seed aleatoria por sessao: a busca NAO repete a mesma trajetoria a cada sessao
    (antes os workers partiam de uma formula fixa de relogio). A seed e impressa na
    abertura da fabrica e salva no aprendizado_<sessao>.json — com ela, a sessao
    inteira e reproduzivel depois."""
    return secrets.randbits(48)
