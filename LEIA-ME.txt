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

NUCLEOS E IAS
  Nucleos: o padrao e "auto" = total da maquina - 1 (8 -> 7). Troque a qualquer momento pelo seletor "núcleos" no painel, ou com --cores N / --cores auto.
  Duas IAs (opcional; so propoem ideias, quem aprova e o funil estatistico com dados reais):
    Claude Sonnet -> explora hipoteses novas.   Gemini (melhor modelo disponivel na sua chave, escolhido automaticamente) -> refina os melhores robos.
    Ative definindo ANTHROPIC_API_KEY e/ou GEMINI_API_KEY (no Colab: Secrets). Nunca cole chaves em chats ou arquivos do repositorio.
    O painel mostra, por IA, quantas ideias enviou, quantas foram testadas e quantas passaram.

MELHORIAS INSPIRADAS NO STRATEGYQUANT (dez/2026)
  * HOLDOUT FINAL: os dados de 01/06/2026 em diante ficam intocados. Nenhuma etapa de geracao, aprendizado, ranking, escolha de lote ou robustez os enxerga.
    So os finalistas (depois de passar na robustez) o veem, uma vez, com custo +50%. TESTE inedito agora vai de 01/07/2025 a 31/05/2026.
  * MONTE CARLO mais forte: alem do embaralhamento, o robo precisa continuar lucrando sem os 5% maiores ganhos, pulando 10% das operacoes ao acaso e com spread +100%.
  * CORRELACAO: um robo novo nao e salvo se a curva diaria dele for 80% ou mais parecida com a de um robo ja salvo que e melhor ou quase igual.
  * O painel mostra a etapa HOLDOUT no funil.
  Observacao: com o ouro caro, uma banca de US$100 pode nao ter margem para abrir cestas de grid. Por isso o holdout testa o mesmo lote nas bancas do funil.
