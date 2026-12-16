# Fábrica de Robôs XAUUSD (ouro)

Sistema completo + dados reais de backtest. Tudo fica neste repositório do GitHub; não usa Google Drive.

## O que tem aqui

- `factory/` o sistema (motor, painel web, teste em ticks, qualidade, exportador MQL5, Telegram)
- `XAUUSD_M1.csv` velas de 1 minuto do ouro (HFM, jul/2022 a dez/2026), base dos testes
- `ticks_1s.npz` ticks reais de compra/venda da HFM (16/11 a 10/12/2026) em barras de 1 segundo
- `iniciar_windows.bat` abre o sistema no Windows
- `Fabrica_de_Robos_Colab.ipynb` roda no Google Colab, baixando este repositório
- `robos_aprovados/` robôs aprovados (.json) e fontes .mq5, enviados pelo Colab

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

## Telegram (Windows)

Crie `factory/telegram.json`: `{"token": "SEU_TOKEN", "chat_id": "ID_DO_GRUPO", "digest_minutes": 60}`. O arquivo é ignorado pelo git. Nunca o compartilhe.

## Avisos honestos

- A simulação usa velas de 1 min; no MT5 real com ticks ela superestimou o lucro em ~5x. Por isso o sistema aplica desconto (lucro x0,25, queda x2,5), exige PF>=1,3, Sharpe>=1, meses/janelas positivos e lucro nos ticks reais.
- Nenhum resultado é garantia de lucro. Valide todo robô no Strategy Tester do MT5 (ticks reais) e em demo. Os robôs só devem rodar em conta DEMO.
