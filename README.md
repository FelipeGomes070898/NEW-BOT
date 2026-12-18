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

## Avisos honestos

- A simulação usa velas de 1 min; no MT5 real com ticks ela superestimou o lucro em ~5x. Por isso o sistema aplica desconto (lucro x0,25, queda x2,5), exige PF>=1,3, Sharpe>=1, meses/janelas positivos e lucro nos ticks reais.
- Nenhum resultado é garantia de lucro. Valide todo robô no Strategy Tester do MT5 (ticks reais) e em demo. Os robôs só devem rodar em conta DEMO.

## Testes estilo StrategyQuant (já no motor)

- Treino, validação e teste para desenvolver; **holdout final intocado** (01/05/2026 a 15/11/2026): só os finalistas o veem, uma vez.
- Razão OOS/IS mínima na validação.
- Monte Carlo: embaralha a ordem das trades, remove os maiores ganhos, omite operações, spread +100% e variação de parâmetros.
- Walk-forward de 6 meses e walk-forward com reotimização.
- Confirmação em ticks reais (16/11 a 10/12/2026).
- Correlação entre robôs: não salva quem repete a curva diária (correlação acima de 0,85) de um robô salvo melhor.

Ainda faltam: checar outros timeframes, mais ticks reais (exportar do MT5) e conciliação operação a operação com o Strategy Tester.

## Baixar robôs pelo painel

- **🏆 Aprovados** e **🎯 Quase lá** têm o link **⬇ baixar EA (.mq5)**: baixa um zip com `Experts/Fab_N.mq5`, `Include/FactoryCore.mqh`, o `.json` e um `LEIA-ME.txt`.
- **Quase lá** lista robôs que passaram treino e validação e pararam antes da meta final, os mais avançados primeiro. Eles NÃO foram aprovados: o `LEIA-ME.txt` do zip diz em qual etapa pararam. A lista guarda os 300 mais recentes e some quando a fábrica reinicia.

## Padrões atuais

Meta US$ 30/dia, banca US$ 1.000 e pelo menos 70% dos meses positivos. Tudo muda em **⚙ configurações**.

## Funil atual (ordem, do mais barato ao mais caro)

Treino → Validação → **Custo real** (treino com custos 5x) → Conta → Aprimorar → **Qualidade** (PF, Sharpe, meses positivos, janelas, com custos 5x) → Robustez (spread +50%, vizinhança, Monte Carlo, sem maiores ganhos, ordens omitidas, walk-forward, teste inédito) → Ticks reais → Holdout → Meta.
Nenhum critério final foi afrouxado. A Qualidade e o Custo real foram adiantados porque são baratos e reprovam quase tudo; isso deixou a busca cerca de 6 vezes mais rápida (medido em 2 núcleos).

## Aprimorar meu robô (painel → botão azul "🔧 Aprimorar meu robô")
Envie o EA (.mq5) e o .set. `factory/meurobo_core.py` emula o EA em velas M5 do HFM (Numba); `factory/meurobo.py` busca parâmetros melhores (evolução) e valida no funil
desenvolvimento → robustez (Monte Carlo, vizinhança, custo dobrado) → HOLDOUT → meta diária em escada. Saída: zip com `.mq5` (só os valores padrão dos inputs mudam), `.set`, relatório e curva esperada.

### Votação de indicadores (prever alta/baixa)
O aprimorador testa um filtro que soma os votos de 11 indicadores no M5 (EMAs, RSI, MACD, Estocástico, CCI, Bollinger, ROC, vela, abertura do dia, tendência de 4h) e só abre compra/venda se o saldo de votos permitir.
Modo 0 = a favor da maioria, modo 1 = contra a maioria (reversão). Em `factory`: `meurobo_core.votes()` (emulador) e `InpXVote*` (injetados no .mq5). A busca escolhe sozinha modo, saldo mínimo e quais indicadores votam.
