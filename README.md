FABRICA DE ROBOS XAUUSD (ouro) - sistema completo + dados de backtest
=====================================================================

O QUE TEM NESTE ZIP
  factory/            o sistema (motor, painel web, teste em ticks, qualidade, exportador MQL5, Telegram)
  XAUUSD_M1.csv       velas de 1 minuto do ouro (HFM, jul/2022 a dez/2026) - dados reais, base dos testes
  ticks_1s.npz        ticks reais de compra/venda da HFM (16/11 a 10/12/2026) em barras de 1 segundo
  iniciar_windows.bat abre o sistema no Windows
  Fabrica_de_Robos_Colab.ipynb   para rodar no Google Colab (clona este repositorio)

COMO USAR NO PC (Windows)
  1. Instale o Python 3.10+ e rode:  pip install numpy pandas
  2. Extraia este zip numa pasta (mantenha factory/ e os dois arquivos de dados lado a lado)
  3. De dois cliques em iniciar_windows.bat   (ou:  cd factory  e  python server.py 8765 --cores 2)
  4. Abra http://localhost:8765
  Para escolher a quantidade de nucleos:  python server.py 8765 --cores 4

COMO USAR NO GOOGLE COLAB (sem Drive)
  1. Abra Fabrica_de_Robos_Colab.ipynb no Colab (ele baixa o sistema e os dados deste repositorio do GitHub)
  2. Escolha os nucleos na celula 1 e use Ambiente de execucao > Executar tudo

TELEGRAM (opcional)
  No PC: crie factory/telegram.json assim:   {"token": "SEU_TOKEN_DO_BOTFATHER", "chat_id": "ID_DO_GRUPO", "digest_minutes": 60}
  No Colab: guarde TELEGRAM_BOT_TOKEN e TELEGRAM_CHAT_ID em Secrets (o notebook cria o arquivo na hora).
  Esse arquivo esta no .gitignore: nunca compartilhe nem suba o token para o GitHub.

OS ROBOS GERADOS
  Ficam em factory/aprovados/ (.json). No Windows o sistema tambem exporta o .mq5 para a pasta Experts do MT5
  (ajuste o caminho em factory/export_mq5.py, variavel MT5, ou defina FAB_MT5). Os robos so rodam em conta DEMO.

AVISOS HONESTOS
  - A simulacao usa velas de 1 min; no MT5 real com ticks ela superestimou o lucro em ~5x. Por isso o sistema aplica
    desconto (lucro x0,25, queda x2,5), exige PF>=1,3, Sharpe>=1, meses/janelas positivos e lucro nos ticks reais.
  - Nenhum resultado e garantia de lucro. Valide todo robo no Strategy Tester do MT5 (ticks reais) e em demo.

TESTES NOVOS (inspirados no StrategyQuant)
  Periodos: TREINO 07/2022-07/2024, VALIDACAO ate 07/2025, TESTE ate 05/2026, HOLDOUT 05/2026-15/11/2026 e TICKS REAIS 16/11-10/12/2026.
  HOLDOUT = periodo final intocado: nenhuma metrica de desenvolvimento (robustez, qualidade, ranking, lote, aprendizado) enxerga esses meses. So finalistas
  (que ja passaram em tudo) chegam a ele, e o painel mostra quantos robos o "viram". A margem sobe com o preco do ouro, entao o lote e reduzido se preciso.
  Validacao: razao OOS/IS (desempenho na validacao / no treino) deve ser >= 0.25.
  Robustez: alem do Monte Carlo antigo, agora ha "sem 5% maiores ganhos", "10% das operacoes omitidas" e "ordem embaralhada: lucro >= drawdown";
  e walk-forward COM reotimizacao do alvo/stop (a cada 6 meses escolhe o melhor nos 12 meses anteriores e testa nos 6 seguintes).
  Correlacao: um robo aprovado cuja curva diaria acompanha (corr > 0.85) um salvo que rende igual ou mais nao e salvo.
