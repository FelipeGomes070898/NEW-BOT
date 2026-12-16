# XAU QUANT AI ENGINE

Motor de pesquisa quantitativa para gerar, testar e validar robôs MT5 (XAUUSD) com dados reais, rodando no Google Colab.

**Armazenamento: GitHub.** Este repositório substitui o Google Drive: código, configuração, relatórios e checkpoints ficam aqui.

## Regras do projeto

- Nunca inventar ticks, fabricar candles ou aprovar robôs com resultados simulados como se fossem reais.
- Candles M1 não viram ticks fictícios. Sem ticks no período, o teste é identificado como teste de candles.
- A IA propõe hipóteses; a aprovação é feita por regras estatísticas independentes.

## Estrutura

```
00_CONFIG/            configurações (settings, risco, mercado)
01_DATA/              RAW_TICKS, RAW_CANDLES, PROCESSED, DATA_VALIDATION
02_AI_ENGINE/         geração, análise e evolução de estratégias
03_PARALLEL_ENGINE/   CPU manager, worker pool, scheduler
04_BACKTEST/          motor de ticks, simulador de execução, custos
05_VALIDATION/        walk-forward, Monte Carlo, robustez
06_RANKING/           score e ranking
07_MQL5/              EA_GENERATOR e APPROVED_EAS
08_REPORTS/           performance e rejected_strategies
XAU_QUANT_AI_COLAB.ipynb
```

## Como usar no Colab

1. Abra `XAU_QUANT_AI_COLAB.ipynb` pelo GitHub (Arquivo → Abrir notebook → GitHub → `FelipeGomes070898/NEW-BOT`).
2. Execute as células. O notebook clona este repositório e mede os núcleos disponíveis.
3. Para salvar checkpoints e relatórios de volta no GitHub, crie nos Secrets do Colab a chave `GITHUB_TOKEN` (token com permissão de escrita só neste repositório).

## Dados grandes

O GitHub recusa arquivos acima de 100 MB. Dados de ticks em Parquet devem usar Git LFS ou ser particionados por mês em arquivos menores.

## Segredos

Tokens (Telegram, GitHub) ficam nos Secrets do Colab ou em arquivos ignorados pelo `.gitignore`. Nunca no repositório.
