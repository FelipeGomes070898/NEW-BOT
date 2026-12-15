# XAU QUANT AI ENGINE (HFM · XAUUSD)

Laboratório para pesquisar, testar e validar EAs MT5 com **ticks reais**. Nada é simulado: o motor recusa dados
de procedência sintética (`FakeDataError`), não cria candles sem ticks e não preenche lacunas.

## Como começar
1. Este projeto vive na raiz do repositório `NEW-BOT`.
2. No Colab, crie o segredo `GITHUB_TOKEN` (Secrets), abra `XAU_QUANT_AI_COLAB.ipynb` e siga as células em ordem.
   Os ticks ficam no disco local do Colab (não vão ao GitHub); relatórios e checkpoint são enviados pela célula 7b.
3. **Antes**: confira `00_CONFIG/market_config.yaml` na sua conta HFM (contrato, dígitos, comissão, alavancagem,
   fuso do servidor) e mude `verified: true`. Enquanto estiver `false`, os relatórios saem com aviso.

## Painel ao vivo
A célula 6a abre uma janela externa com os robôs sendo gerados e testados em tempo real (`03_PARALLEL_ENGINE/dashboard`).
Para ver de outro lugar, abra `index.html?src=<URL do status.json>`.

## Duas IAs (Claude Sonnet + Gemini)
Chaves nos Secrets do Colab: `ANTHROPIC_API_KEY` e `GEMINI_API_KEY`. Cada IA propõe robôs em lote (só com resultados in-sample),
a outra revisa e pode vetar; depois da execução ambas escrevem um parecer (somente relatório). Nenhuma IA aprova robô e nenhuma vê
dados de validação/cofre durante a geração. Claude usa só Sonnet (`claude_model` no `settings.yaml`); o Gemini é descoberto pela sua
chave (maior versão/nível) e pode ser trocado no painel.

## O que está pronto e testado (22 testes automatizados)
- Armazenamento Parquet (ano/mês/dia) com checksum SHA-256, validação de ordem/duplicatas/spread/lacunas.
- Importador Dukascopy (.bi5 original preservado) e do CSV exportado pelo MT5 da HFM (`ExportTicks.mq5`), conversão
  do fuso do servidor para UTC e conferência cruzada de fuso entre fontes.
- Backtester tick a tick (Numba): compra no ASK, venda no BID, spread real, comissão, slippage, stop em mercado,
  TP limite, margem, lote mínimo, ruína. Sem look-ahead (testado).
- 5 famílias de estratégia, gerador, evolução controlada, deduplicação por hash.
- Paralelismo por processos (detecção de núcleos/RAM), checkpoint SQLite e retomada.
- Validação: períodos cronológicos, janelas futuras, **cofre de uso único**, Monte Carlo, custo estressado,
  vizinhança de parâmetros, faixas A/B/C por regras estatísticas (Bonferroni sobre as tentativas do cofre).
- Controle negativo: em dados aleatórios sem vantagem, o motor aprovou 0 robôs.
- Gerador de EA MQL5 (A/B) — **não compilado** neste ambiente.

## Limites conhecidos (honestidade)
- Swap/rollover não é simulado. Valores de `market_config.yaml` são ponto de partida até você conferir.
- Validação "walk-forward" aqui é *anchored forward validation* com parâmetros fixos (sem reotimizar por janela).
- Não existe garantia de achar vantagem no XAUUSD; metas de US$ 5–50/dia são indicador de pesquisa.
- O EA gerado precisa ser compilado e conferido no Strategy Tester da HFM (ticks reais) antes de qualquer uso.
- Divisor de preço da Dukascopy (1000 para XAUUSD) tem trava de sanidade, mas confirme no primeiro dia baixado.
