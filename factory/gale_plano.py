"""Martingale (GALE) para opções binárias de 1 min, até 2 gales: perdeu a entrada -> repete a MESMA direção na vela seguinte com valor maior.
Atenção: o gale NÃO cria vantagem. Ele troca muitas vitórias pequenas por raras perdas grandes. Com acerto médio abaixo do equilíbrio, o prejuízo esperado continua igual; só demora mais a aparecer.
Este arquivo tem: simular() (usado pela fábrica para medir no holdout) e Placar (usado pelos robôs do PC para avisar entrada, gale 1, gale 2 e conferir o resultado)."""
import csv, datetime as dt
import numpy as np

def valores(payout, gales=2, modo="dobra", base=1.0):
    """valor de cada entrada (nível 0..gales). dobra: 1,2,4 | recuperar: cada gale repõe TODAS as perdas e ainda lucra 1 base"""
    v = [base]; perdas = base
    for _ in range(gales):
        s = base * 2 * v[-1] / base if modo == "dobra" else (perdas + base) / payout
        v.append(s); perdas += s
    return v

def simular(op, cl, idx, direcao, payout=0.85, gales=2, modo="dobra"):
    """op, cl: abertura/fechamento (arrays). idx: posições das velas-sinal (fechadas); direcao: +1 COMPRA / -1 VENDA para cada sinal.
    Cada ciclo ocupa as velas idx+1 .. idx+1+gales; sinais que caem dentro de um ciclo aberto são ignorados."""
    n = len(cl); cor = np.sign(cl - op); v = valores(payout, gales, modo); custo_total = sum(v)
    livre = -1; lucro = 0.0; curva = []; ciclos = ganhos_nivel = [0] * (gales + 1); ganhos_nivel = [0] * (gales + 1); perdidos = 0; seq = 0; pior_seq = 0; empates = 0; n_c = 0
    for i, dr in zip(idx, direcao):
        if i <= livre or i + 1 + gales >= n: continue
        perdas = 0.0; resolvido = False
        for k in range(gales + 1):
            j = i + 1 + k; r = cor[j]
            if r == 0: empates += 1; resolvido = True; livre = j; break           # doji: entrada devolvida, ciclo encerra
            if r == dr: lucro += v[k] * payout - perdas; ganhos_nivel[k] += 1; seq = 0; resolvido = True; livre = j; break
            perdas += v[k]
        if not resolvido: lucro -= perdas; perdidos += 1; seq += 1; pior_seq = max(pior_seq, seq); livre = i + 1 + gales
        n_c += 1; curva.append(lucro)
    if n_c == 0: return dict(ciclos=0)
    c = np.array(curva); dd = float((np.maximum.accumulate(c) - c).max()); ganhos = sum(ganhos_nivel)
    return dict(ciclos=n_c, ganhos=ganhos, ganhos_por_nivel=ganhos_nivel, perdidos=perdidos, taxa_ciclo=ganhos / max(n_c - empates, 1), lucro=float(lucro), roi_ciclo=float(lucro) / n_c,
                drawdown=dd, pior_sequencia_perdidos=pior_seq, maior_entrada=max(v), custo_ciclo_perdido=custo_total, valores=v, empates=empates)

class Placar:
    """usado pelos robôs do PC. Fluxo: abrir(acao) -> a cada vela fechada chame fecha(open, close) -> se continuar em gale, pend segue aberto."""
    def __init__(s, payout, gales=2, modo="dobra", base=1.0, arquivo="robo_log.csv"):
        s.payout, s.gales, s.modo, s.base, s.arq = payout, gales, modo, base, arquivo; s.v = valores(payout, gales, modo, base)
        s.pend = None; s.nivel = 0; s.perdas = 0.0; s.ciclos = s.ganhos = s.perdidos = 0; s.lucro = 0.0; s.entradas = s.acertos = 0; s.seq = s.pior = 0
    def livre(s): return s.pend is None
    def abrir(s, acao, texto=""):
        s.pend = acao; s.nivel = 0; s.perdas = 0.0
        print(f"   ENTRADA: {acao} valor {s.v[0]:.2f}  {texto}".rstrip())
    def fecha(s, o, c):
        if not s.pend: return
        real = "COMPRA" if c > o else ("VENDA" if c < o else "DOJI"); val = s.v[s.nivel]; s.entradas += 1
        if real == "DOJI": print("   doji: entrada devolvida, ciclo encerrado."); s._log(real, "EMPATE", 0.0); s.pend = None; return
        if real == s.pend:
            ganho = val * s.payout - s.perdas; s.lucro += ganho; s.acertos += 1; s.ciclos += 1; s.ganhos += 1; s.seq = 0
            print(f"   ACERTOU{'' if s.nivel == 0 else ' no GALE ' + str(s.nivel)}: ciclo +{ganho:.2f} | {s.resumo()}"); s._log(real, f"ACERTOU_G{s.nivel}", ganho); s.pend = None; return
        s.perdas += val
        if s.nivel < s.gales:
            s.nivel += 1; s._log(real, f"ERROU_G{s.nivel - 1}", -val)
            print(f"   ERROU -> GALE {s.nivel}: repetir {s.pend} na próxima vela com valor {s.v[s.nivel]:.2f}")
        else:
            s.lucro -= s.perdas; s.ciclos += 1; s.perdidos += 1; s.seq += 1; s.pior = max(s.pior, s.seq); s._log(real, "CICLO_PERDIDO", -s.perdas)
            print(f"   PERDEU O CICLO: -{s.perdas:.2f} | {s.resumo()}"); s.pend = None
    def resumo(s): return f"ciclos {s.ganhos}/{s.ciclos} ganhos | lucro {s.lucro:+.2f} (em x do valor base) | pior sequência de ciclos perdidos {s.pior}"
    def _log(s, real, res, v):
        try:
            with open(s.arq, "a", newline="") as f: csv.writer(f).writerow([dt.datetime.now().isoformat(timespec="seconds"), s.pend, real, res, round(v, 4)])
        except Exception: pass
