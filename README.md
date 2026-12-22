# Fábrica de Robôs XAUUSD (ouro)

Sistema completo + dados reais de backtest. Tudo fica neste repositório do GitHub; não usa Google Drive.

## O que tem aqui

- `factory/` o sistema (motor, painel web, teste em ticks, qualidade, exportador MQL5, Telegram)
- `XAUUSD_M1.csv` velas de 1 minuto do ouro (HFM, jul/2022 a dez/2026), base dos testes
- `ticks_1s.npz` ticks reais de compra/venda da HFM (16/11 a 10/12/2026) em barras de 1 segundo
- `iniciar_windows.bat` abre o sistema no Windows
- `Fabrica_de_Robos_Colab.ipynb` roda no Google Colab e abre o painel num link externo (túnel Cloudflare, protegido por senha no link)
- Branch `dados` (separado do código): `robos_aprovados/<sessão>/` (.json e .mq5) e `memoria/` (o que já foi testado + aprendizado, para não repetir testes quando o Colab reinicia)

## Windows

1. Instale o Python 3.10+ e rode `pip install numpy pandas`
2. Clone ou baixe este repositório
3. Dois cliques em `iniciar_windows.bat` (ou `cd factory` e `python server.py 8765 --cores 2`)
4. Abra http://localhost:8765

## Google Colab

1. Abra `Fabrica_de_Robos_Colab.ipynb` pelo GitHub (Arquivo → Abrir notebook → GitHub).
2. Crie nos Secrets do Colab a chave `GITHUB_TOKEN` (permissão de escrita só neste repositório) para salvar os robôs de volta aqui.
3. Opcional, para o Telegram: Secrets `TELEGRAM_BOT_TOKEN` e `TELEGRAM_CHAT_ID`.
4. Ambiente de execução → Executar tudo.

## Configurações no painel

O botão **⚙ configurações** do painel muda, com a fábrica rodando: núcleos em uso, meta US$/dia, parar após N robôs, evolução e aprendizado, banca, queda máxima e as qualidades mínimas (fator de lucro, Sharpe, operações, meses e janelas positivas, OOS/IS). Vale para os próximos robôs testados.

## Telegram (Windows)

Crie `factory/telegram.json`: `{"token": "SEU_TOKEN", "chat_id": "ID_DO_GRUPO", "digest_minutes": 60}`. O arquivo é ignorado pelo git. Nunca o compartilhe.

## Configuração única (`factory/config.py`)

Banca, desconto (haircut), custos de execução, risco e **todos** os portões de aprovação vivem num arquivo só: `factory/config.py`. Motor, painel, teste de ticks, exportador e aprimorador leem de lá — não existem mais cópias divergentes (a banca era 1.000 num lugar e o haircut era 0,25 no motor e 0,5 no aprimorador; hoje a config manda: banca US$ 1.000, haircut 0,25). Para mudar um critério, mude lá. Os valores de comissão/swap/slippage são **estimativas conservadoras** — confirme contra o extrato real da sua conta HFM e atualize no `config.py`.

Novidades da auditoria de 2026-12-21, já no motor:

- **Mínimo de operações da Qualidade: 200** (era 150) — aproximadamente 10× os ~20 genes de uma spec, para reduzir aprovação por sorte.
- **Trava de cauda para grade/martingale:** robô com `mult > 1` ou mais de uma posição aberta (níveis > 1) só aprova se, no lote escolhido, a pior cesta perder no máximo 10% da banca e o pior flutuante não passar de 25% da banca (limites em `config.py`, ajustáveis no painel). Quem estoura a trava nem enxerga o holdout.
- **Seed aleatória por sessão:** cada sessão sorteia uma seed nova, imprime no console e salva no `aprendizado_<sessão>.json` — a busca não repete a mesma trajetória e a sessão continua reproduzível depois.

## Avisos honestos

- A simulação usa velas de 1 min; no MT5 real com ticks ela superestimou o lucro em ~5x. Por isso o sistema aplica desconto (lucro x0,25, queda x2,5), exige PF>=1,3, Sharpe>=1, meses/janelas positivos e lucro nos ticks reais.
- Nenhum resultado é garantia de lucro. **"Aprovado" nesta fábrica é só triagem** — o juiz final, obrigatório antes de qualquer conta real, é: (1) Strategy Tester do MT5 com ticks reais da HFM no ano completo, com PF/DD dentro do portão; (2) conciliação operação a operação entre o Python e o MT5; (3) 4–8 semanas rodando em conta DEMO com o EA real. Sem esses três passos, robô nenhum está validado. Os robôs só devem rodar em conta DEMO.

## Testes estilo StrategyQuant (já no motor)

- Treino, validação e teste para desenvolver; **holdout final intocado** (01/05/2026 a 15/11/2026): só os finalistas o veem, uma vez.
- Razão OOS/IS mínima na validação.
- Monte Carlo: embaralha a ordem das trades, remove os maiores ganhos, omite operações, spread +100% e variação de parâmetros.
- Walk-forward de 6 meses e walk-forward com reotimização.
- Confirmação em ticks reais (16/11 a 10/12/2026).
- Correlação entre robôs: não salva quem repete a curva diária (correlação acima de 0,85) de um robô salvo melhor.

Ainda faltam: checar outros timeframes, mais ticks reais (exportar do MT5) e automatizar a conciliação operação a operação Python × MT5 (hoje ela é manual, pelo pacote de validação). O teste do Strategy Tester em si já está integrado como etapa final do funil (seção "Juiz final" abaixo).

## Baixar robôs pelo painel

- **🏆 Finalistas — aguardando MT5** e **🎯 Quase lá** têm o link **⬇ baixar EA (.mq5)**: baixa um zip com `Experts/Fab_N.mq5`, `Include/FactoryCore.mqh`, o `.json` e um `LEIA-ME.txt`. "Finalistas" são os que passaram em **todas** as etapas da fábrica — eles ainda **não** estão aprovados: ficam na fila do juiz MT5 (última etapa do funil) e o zip deles diz "AGUARDANDO MT5".
- **Quase lá** lista robôs que passaram treino e validação e pararam antes da meta final, os mais avançados primeiro. Eles NÃO foram aprovados: o `LEIA-ME.txt` do zip diz em qual etapa pararam. A lista guarda os 300 mais recentes e some quando a fábrica reinicia.

## Padrões atuais

**Meta flexível** (desde 2026-12-21): não é mais um número exato. Bate a meta quem lucra em média **US$ 10–30/dia** (piso de US$ 10/dia já com o desconto conservador), tem **60–80% dos meses positivos** (piso de 60%) e fecha o período no positivo. O alvo cheio de US$ 30/dia continua existindo como referência exibida (escada/painel). Banca US$ 1.000 e mínimo de 200 operações na Qualidade. Os padrões nascem em `factory/config.py` (`META_DIA_MIN_USD`, `META_DIA_ALVO_USD`, `MESES_POS_MIN_PCT`); o que o painel muda em **⚙ configurações** vale para os próximos robôs testados.

## Funil atual (ordem, do mais barato ao mais caro)

Treino → Validação → **Custo real** (treino com custos 5x) → Conta → Aprimorar → **Qualidade** (PF, Sharpe, meses positivos, janelas, com custos 5x) → Robustez (spread +50%, vizinhança, Monte Carlo, sem maiores ganhos, ordens omitidas, walk-forward, teste inédito) → Ticks reais → **Trava de cauda** (só grade/martingale: pior cesta e pior flutuante limitados, no lote escolhido) → Holdout → Meta (flexível) → **MT5 (juiz final, dentro do Colab)**.
A etapa **MT5 é a última do funil**: quem passa em todas as etapas de Python (inclusive o replay de ticks reais, que continua sendo a peneira rápida logo antes dela) recebe o veredito interno "APROVADO NA FÁBRICA — aguardando MT5", tem o zip salvo em `factory/aprovados/` e entra na fila do juiz. **"Aprovado" de verdade só existe depois do veredito `APROVADO_MT5`** — é ele que fecha o funil e conta nos números (a barra "MT5 ✓" do painel).
**Holdout → MT5 direto:** quem passa no Holdout não espera completar o funil — o zip que a fábrica guarda em `factory/aprovados/holdout/` entra na fila oficial do juiz logo atrás dos finalistas (melhores primeiro), e o veredito grava a origem (`etapa_origem: "holdout"`).
**Refino no MT5:** robô que no teste do juiz rende em média ≥ 30% do depósito **por mês**, mas tem assertividade (meses positivos) abaixo de 70%, ganha até **3 tentativas de afinacao** (`factory/mt5_refino.py`: otimização estreita em volta dos parâmetros dele, validada no mesmo período pelo portão inteiro) mirando **70–80% de meses positivos**. Alcançou → `APROVADO_MT5` refinado, com zip novo já com o `.set` afinado. Não alcançou nas 3 → `REFINO_DESCARTADO`, e nunca volta para a fila. Tentativas registradas em `factory/aprovados/mt5_refinos.jsonl`.
Nenhum critério final foi afrouxado. A Qualidade e o Custo real foram adiantados porque são baratos e reprovam quase tudo; isso deixou a busca cerca de 6 vezes mais rápida (medido em 2 núcleos).

## Juiz final: MT5 dentro do Colab (`factory/mt5_judge.py`)

Tudo acima é **triagem**. Quem passa no funil inteiro ainda é só candidato: a **aprovação de verdade** é o Strategy Tester do MetaTrader 5 — XAUUSD M5, cada tick baseado em ticks reais da HFM, ano completo (2026), depósito US$ 1.000, alavancagem 1:100, otimização desligada — rodando dentro do próprio Colab (MT5 via Wine, tela virtual Xvfb, tudo por linha de comando, sem ninguém clicar). A instalação reusa o `factory/instalar_mt5.py` (Wine 11.6 wow64 Kron4ek com SHA256 conferido + `mt5setup.exe` oficial; o Wine do apt dispara o anti-depurador do MT5).

- **Portão pré-declarado** (em `factory/config.py`, seção `MT5_*`): lucro > 0, PF ≥ 1,20, DD de equity ≤ 30%, ≥ 100 operações, nenhum mês com mais de 50% do lucro total, **lucro médio ≥ US$ 10 por dia de calendário do período** e **≥ 60% dos meses positivos** (a meta flexível, medida no relatório do próprio testador). Mexeu na régua depois de ver o resultado = teste inválido.
- **Vereditos** `APROVADO_MT5` / `REPROVADO_MT5` (e `ERRO_MT5` quando o teste nem acontece; `REFINO_DESCARTADO` para quem esgotou as 3 tentativas de afinacao) ficam gravados em `factory/aprovados/mt5_verdicts.jsonl`, com as métricas (incl. `lucro_dia_medio` e `meses_pos_pct`) e o relatório HTML do testador em `factory/aprovados/mt5_reports/` — a célula 5 salva os dois junto com os robôs. Quem já foi julgado não é julgado de novo.
- **Só robô `APROVADO_MT5` conta como aprovado.** E mesmo ele ainda passa por 4–8 semanas em conta demo antes de qualquer conversa sobre conta real (ver `PACOTE_VALIDACAO_MT5.md` na auditoria).
- **Como usar:** cole as células de `factory/mt5_cells.md` no fim do notebook (9 = preparar o MT5, 10 = julgar os candidatos — finalistas e os do Holdout, 11 = ver vereditos, 12 = juiz contínuo em segundo plano, junto com a fábrica, 13 = otimizar direto no MT5, 14 = diagnóstico nos melhores do Holdout/Robustez). A célula 10 precisa dos Secrets do Colab `MT5_LOGIN`, `MT5_PASSWORD` e `MT5_SERVER` da conta **demo** HFM (é o login que baixa os ticks reais da HFM; sem eles o juiz para e diz o que falta). O prefixo do Wine fica salvo no Drive (`Meu Drive/Fabrica_de_Robos/mt5_prefix.tar.gz`) para não reinstalar a cada sessão.

## Aprimorar meu robô (painel → botão azul "🔧 Aprimorar meu robô")
Envie o EA (.mq5) e o .set. `factory/meurobo_core.py` emula o EA em velas M5 do HFM (Numba); `factory/meurobo.py` busca parâmetros melhores (evolução) e valida no funil
desenvolvimento → robustez (Monte Carlo, vizinhança, custo dobrado) → HOLDOUT → meta diária em escada. Saída: zip com `.mq5` (só os valores padrão dos inputs mudam), `.set`, relatório e curva esperada.

### Votação de indicadores (prever alta/baixa)
O aprimorador testa um filtro que soma os votos de 11 indicadores no M5 (EMAs, RSI, MACD, Estocástico, CCI, Bollinger, ROC, vela, abertura do dia, tendência de 4h) e só abre compra/venda se o saldo de votos permitir.
Modo 0 = a favor da maioria, modo 1 = contra a maioria (reversão). Em `factory`: `meurobo_core.votes()` (emulador) e `InpXVote*` (injetados no .mq5). A busca escolhe sozinha modo, saldo mínimo e quais indicadores votam.
