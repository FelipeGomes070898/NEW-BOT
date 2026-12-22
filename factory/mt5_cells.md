# Células do juiz final MT5 — colar no fim do `Fabrica_de_Robos_Colab.ipynb`

O funil da fábrica é só triagem: quem passa em tudo ainda é **candidato**.
A aprovação de verdade é o Strategy Tester do MT5 (cada tick baseado em
ticks reais da HFM, ano completo), rodando aqui dentro do Colab via Wine.
Cole as 3 células abaixo **depois da célula 8**, na ordem. A lógica fica em
`factory/mt5_judge.py` (atualiza com a célula 2, sem precisar trocar o notebook).

**Antes de rodar a célula 10**, crie nos Secrets do Colab (ícone de chave à
esquerda do notebook) os dados da sua conta **DEMO** HFM — é ela que baixa os
ticks reais da HFM:

- `MT5_LOGIN` — número da conta demo
- `MT5_PASSWORD` — senha da conta demo
- `MT5_SERVER` — servidor da conta (o nome que aparece no seu MT5)

Sem esses 3 Secrets a célula 10 para e diz o que falta. Nada é inventado.

---

## Célula 9 — Preparar o MetaTrader (Wine)

```python
#@title 9) Juiz final MT5: preparar o MetaTrader (Wine, sem tela) { display-mode: "form" }
# Instala/restaura o MT5 dentro do Colab: tela virtual (Xvfb) + Wine. Reusa o
# factory/instalar_mt5.py do repo (Wine 11.6 wow64 + mt5setup oficial — o
# Wine do apt dispara o anti-depurador do MT5). O prefixo fica salvo no Drive
# (Meu Drive/Fabrica_de_Robos/mt5_prefix.tar.gz) — nas próximas sessões ele
# restaura em vez de instalar do zero. Rode UMA vez por sessão, antes da 10.
import os, sys, importlib
ROOT = globals().get('ROOT') or '/content/NEW-BOT'; FAC = ROOT + '/factory'
sys.path.insert(0, FAC)
import mt5_judge; importlib.reload(mt5_judge)
mt5_judge.preparar()
```

## Célula 10 — Julgar os aprovados da fábrica

```python
#@title 10) Juiz final MT5: julgar os aprovados da fábrica { display-mode: "form" }
# Pega os candidatos da fila oficial — os que passaram em TODAS as etapas
# da fábrica e, logo atrás, quem passou no HOLDOUT (vai direto para o MT5)
# — e roda cada um no Strategy Tester: XAUUSD M5, cada tick baseado em
# ticks reais, ano completo, depósito e portão de factory/config.py.
# Quem já tem veredito NÃO é julgado de novo. Pode levar muitos minutos por
# robô (ano inteiro em ticks reais) — deixe rodando.
import os, sys, importlib
ROOT = globals().get('ROOT') or '/content/NEW-BOT'; FAC = ROOT + '/factory'
sys.path.insert(0, FAC)
import mt5_judge; importlib.reload(mt5_judge)
resultados = mt5_judge.julgar_aprovados()
for r in resultados:
    print(r['robo'], '->', r['veredito'])
```

## Célula 11 — Ver os vereditos

```python
#@title 11) Juiz final MT5: ver vereditos { display-mode: "form" }
# Lê factory/aprovados/mt5_verdicts.jsonl (o mesmo arquivo que a célula 5
# salva junto com os robôs) e imprime a tabela: robô, veredito, lucro, PF,
# DD, operações e onde está o relatório HTML do testador.
import os, sys, importlib
ROOT = globals().get('ROOT') or '/content/NEW-BOT'; FAC = ROOT + '/factory'
sys.path.insert(0, FAC)
import mt5_judge; importlib.reload(mt5_judge)
mt5_judge.mostrar_vereditos()
```

---

### Como ler o resultado

- **APROVADO_MT5** — passou em TODOS os itens do portão pré-declarado
  (`factory/config.py`, seção MT5_*): lucro > 0, PF ≥ 1,20, DD ≤ 30%,
  ≥ 100 operações, nenhum mês com mais de 50% do lucro, lucro médio
  ≥ US$ 10/dia de calendário e ≥ 60% dos meses positivos (a meta
  flexível). **Só esse robô conta como aprovado de verdade** — e o
  próximo passo dele é 4–8 semanas em conta demo
  (PACOTE_VALIDACAO_MT5.md), não conta real.
- **REFINO** — robô com lucro médio mensal ≥ 30% do depósito mas
  assertividade < 70% ganha até 3 tentativas de afinacao no MT5
  (`factory/mt5_refino.py`) mirando 70–80% de meses positivos: vira
  `APROVADO_MT5` refinado (zip novo com o `.set` afinado) ou, falhando
  nas 3, `REFINO_DESCARTADO` — e nunca volta para a fila.
- **REPROVADO_MT5** — reprovou em algum item do portão. Não se re-roda com
  o `.set` "ajeitado" até passar: isso é overfitting manual.
- **ERRO_MT5** — o teste nem aconteceu (compilação com erro, login que não
  autenticou, relatório que não foi gerado). O motivo fica gravado no
  veredito; corrigida a causa, ele pode ser julgado de novo.

---

## Célula 13 — Otimizar direto no MT5 (segundo caminho de geração)

```python
#@title 13) Otimizar direto no MT5 { display-mode: "form" }
# O SEGUNDO caminho: em vez de sortear estruturas em Python, otimiza os
# PARAMETROS de um EA-modelo DENTRO do Strategy Tester (genetico, ticks
# reais), no periodo de OTIMIZACAO da config (2022-2025). Os melhores
# passes sao VALIDADOS em teste unico no periodo intocado (2026) pelo
# MESMO portao do juiz; so quem passa vira candidato em
# factory/aprovados/mt5_otimizados.jsonl (origem_geracao=otimizador_mt5).
# Precisa: celula 9 rodada (MT5 instalado) e os Secrets MT5_* da demo HFM.
# Divide a trava de processo unico com o juiz: nao rode com a celula 10/12
# julgando ao mesmo tempo (a rodada espera/pula com aviso).
# AVISO: otimizacao em ticks reais via Wine e LENTA — as faixas padrao do
# modelo (ema_cross: InpA, InpB, InpTpAtr, InpSlAtr) sao pequenas de
# proposito. Alargou a faixa = multiplique o tempo.
import os, sys, importlib
ROOT = globals().get('ROOT') or '/content/NEW-BOT'; FAC = ROOT + '/factory'
sys.path.insert(0, FAC)
import mt5_optimizer; importlib.reload(mt5_optimizer)
resultados = mt5_optimizer.otimizar()
for r in resultados:
    print(r['robo'], '| passe', r['passe_otimizacao']['passe'], '->', r['veredito'],
          '| validacao: lucro', r.get('lucro'), 'PF', r.get('pf'), 'DD', r.get('dd_pct'), 'trades', r.get('trades'))
print('candidatos do otimizador ficam em factory/aprovados/mt5_otimizados.jsonl (a celula 5 salva junto).')
```

---

## Célula 14 — Diagnóstico MT5 (testa os melhores do Holdout/Robustez)

```python
#@title 14) Diagnóstico MT5 (testa os melhores do Holdout/Robustez) { display-mode: "form" }
# MODO DIAGNOSTICO (teste de fumaca): roda no Strategy Tester os
# quase-finalistas que a fabrica ja guardou — quem passou no HOLDOUT
# primeiro, depois os da ROBUSTEZ (os 3 melhores) — pelo MESMO pipeline
# do juiz, para provar a maquina inteira sem esperar um finalista
# completo do funil. Os vereditos vao para
# factory/aprovados/mt5_diagnostico.jsonl com diagnostico=true: NAO sao
# aprovacao, NAO entram em mt5_verdicts.jsonl e nao contam em numero
# nenhum do painel/funil. Precisa: celula 9 rodada (MT5 instalado) e os
# Secrets MT5_* da demo HFM. Um juiz por vez: nao rode junto com a
# celula 10/12 julgando.
import os, sys, importlib
ROOT = globals().get('ROOT') or '/content/NEW-BOT'; FAC = ROOT + '/factory'
sys.path.insert(0, FAC)
import mt5_judge; importlib.reload(mt5_judge)
resultados = mt5_judge.julgar_diagnostico(3)
for r in resultados:
    print(r['robo'], '->', r['veredito'], '(diagnóstico — não é aprovação)')
```
