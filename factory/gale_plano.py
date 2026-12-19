"""Martingale (GALE) para opções binárias de 1 min, até 2 gales: perdeu a entrada -> repete a MESMA direção na vela seguinte com valor maior.
Atenção: o gale NÃO cria vantagem. Ele troca muitas vitórias pequenas por raras perdas grandes. Com acerto médio abaixo do equilíbrio, o prejuízo esperado continua igual; só demora mais a aparecer.
Este arquivo tem: simular() (usado pela fábrica para medir no holdout) e Placar (usado pelos robôs do PC para avisar entrada, gale 1, gale 2 e conferir o resultado)."""
import csv, re, datetime as dt
import numpy as np

def valores(payout, gales=2, modo="dobra", base=1.0):
    """valor de cada entrada (nível 0..gales). dobra: 1,2,4 | recuperar: cada gale repõe TODAS as perdas e ainda lucra 1 base"""
    v = [base]; perdas = base
    for _ in range(gales):
        s = base * 2 * v[-1] / base if modo == "dobra" else (perdas + base) / payout
        v.append(s); perdas += s
    return v

CFG_PADRAO = dict(gales=2, modo="dobra", base=1.0, ciclos_sessao=0, stop_win=0, stop_loss=0, pausa=0, banca=0.0)

def limpa_cfg(c):
    """valida a escolha do painel: gales 0-2, modo dobra/recuperar, base>0, ciclos/stops >=0, pausa em velas, banca em dinheiro (0 = sem limite)"""
    c = dict(c or {}); o = dict(CFG_PADRAO)
    o["gales"] = int(min(2, max(0, float(c.get("gales", 2))))); o["modo"] = "recuperar" if str(c.get("modo", "dobra")).startswith("rec") else "dobra"
    o["base"] = max(0.01, float(c.get("base", 1) or 1)); o["banca"] = max(0.0, float(c.get("banca", 0) or 0))
    for k in ("ciclos_sessao", "stop_win", "stop_loss", "pausa"): o[k] = int(max(0, float(c.get(k, 0) or 0)))
    return o

def descreve(c):
    t = f"{c['gales']} gale(s)" + (f" {c['modo']}" if c["gales"] else "")
    if c["ciclos_sessao"]: t += f", sessão de {c['ciclos_sessao']} ciclos"
    if c["stop_win"]: t += f", stop win {c['stop_win']}"
    if c["stop_loss"]: t += f", stop loss {c['stop_loss']}"
    if c["pausa"]: t += f", pausa {c['pausa']} velas"
    if c["banca"]: t += f", banca {c['banca']:g} (base {c['base']:g})"
    return t

def simular(op, cl, idx, direcao, payout=0.85, gales=2, modo="dobra", ciclos_sessao=0, stop_win=0, stop_loss=0, pausa=0, banca=0.0, base=1.0):
    """op, cl: abertura/fechamento (arrays). idx: posições das velas-sinal (fechadas); direcao: +1 COMPRA / -1 VENDA para cada sinal.
    Cada ciclo ocupa as velas idx+1 .. idx+1+gales; sinais que caem dentro de um ciclo aberto são ignorados.
    Sessão = grupo de ciclos que termina ao atingir ciclos_sessao, stop_win (ciclos ganhos) ou stop_loss (ciclos perdidos); depois espera 'pausa' velas. banca>0: para quando não cobre o próximo ciclo (lucro sempre em x valor base)."""
    n = len(cl); cor = np.sign(cl - op); v = valores(payout, gales, modo); custo_total = sum(v)
    banca_u = (banca / base) if banca else 0.0
    livre = -1; lucro = 0.0; curva = []; ganhos_nivel = [0] * (gales + 1); perdidos = 0; seq = 0; pior_seq = 0; empates = 0; n_c = 0
    s_c = s_g = s_p = 0; s_l0 = 0.0; sessoes = []; pausa_ate = -1; quebrou = False
    for i, dr in zip(idx, direcao):
        if i <= livre or i < pausa_ate or i + 1 + gales >= n: continue
        if banca_u and banca_u + lucro < custo_total: quebrou = True; break
        perdas = 0.0; resolvido = False; ganhou = False
        for k in range(gales + 1):
            j = i + 1 + k; r = cor[j]
            if r == 0: empates += 1; resolvido = True; livre = j; break           # doji: entrada devolvida, ciclo encerra
            if r == dr: lucro += v[k] * payout - perdas; ganhos_nivel[k] += 1; seq = 0; resolvido = True; livre = j; ganhou = True; break
            perdas += v[k]
        if not resolvido: lucro -= perdas; perdidos += 1; seq += 1; pior_seq = max(pior_seq, seq); livre = i + 1 + gales
        n_c += 1; curva.append(lucro)
        if resolvido and not ganhou: continue                                      # doji não conta para a sessão
        s_c += 1; s_g += int(ganhou); s_p += int(not ganhou)
        if (ciclos_sessao and s_c >= ciclos_sessao) or (stop_win and s_g >= stop_win) or (stop_loss and s_p >= stop_loss):
            sessoes.append(lucro - s_l0); s_c = s_g = s_p = 0; s_l0 = lucro; pausa_ate = livre + 1 + pausa
    if s_c: sessoes.append(lucro - s_l0)
    if n_c == 0: return dict(ciclos=0, quebrou=quebrou)
    c = np.array(curva); dd = float((np.maximum.accumulate(c) - c).max()); ganhos = sum(ganhos_nivel)
    out = dict(ciclos=n_c, ganhos=ganhos, ganhos_por_nivel=ganhos_nivel, perdidos=perdidos, taxa_ciclo=ganhos / max(n_c - empates, 1), lucro=float(lucro), roi_ciclo=float(lucro) / n_c,
               drawdown=dd, pior_sequencia_perdidos=pior_seq, maior_entrada=max(v), custo_ciclo_perdido=custo_total, valores=v, empates=empates, quebrou=quebrou)
    if ciclos_sessao or stop_win or stop_loss:
        sa = np.array(sessoes); out.update(sessoes=len(sa), sessoes_positivas=int((sa > 0).sum()), pior_sessao=float(sa.min()), melhor_sessao=float(sa.max()))
    return out

def cenarios(op, cl, idx, direcao, payout, cfg=None):
    """4 planos fixos para comparar + 'SUA ESCOLHA' (a configuração do painel: gales, modo, sessões, stops, banca)"""
    c = limpa_cfg(cfg)
    r = {"sem gale": simular(op, cl, idx, direcao, payout, 0), "1 gale (dobra)": simular(op, cl, idx, direcao, payout, 1, "dobra"), "2 gales (dobra 1-2-4)": simular(op, cl, idx, direcao, payout, 2, "dobra"), "2 gales (recupera tudo)": simular(op, cl, idx, direcao, payout, 2, "recuperar")}
    r["SUA ESCOLHA: " + descreve(c)] = simular(op, cl, idx, direcao, payout, c["gales"], c["modo"], c["ciclos_sessao"], c["stop_win"], c["stop_loss"], c["pausa"], c["banca"], c["base"])
    return r

def aplicar_config(txt, cfg):
    """grava a escolha do painel no bloco de configuração do robô exportado"""
    c = limpa_cfg(cfg)
    for k, nome in (("gales", "GALES"), ("base", "BASE"), ("ciclos_sessao", "CICLOS_SESSAO"), ("stop_win", "STOP_WIN"), ("stop_loss", "STOP_LOSS"), ("pausa", "PAUSA_VELAS"), ("banca", "BANCA")):
        txt = re.sub(rf"^{nome} = [^\s#]+", f"{nome} = {c[k]!r}", txt, flags=re.M)
    return re.sub(r'^MODO_GALE = "[^"]*"', f'MODO_GALE = "{c["modo"]}"', txt, flags=re.M)

class Placar:
    """usado pelos robôs do PC. Fluxo: abrir(acao) -> a cada vela fechada chame fecha(open, close). Sessões: encerra ao atingir ciclos_sessao / stop_win / stop_loss e espera 'pausa' velas."""
    def __init__(s, payout, gales=2, modo="dobra", base=1.0, arquivo="robo_log.csv", ciclos_sessao=0, stop_win=0, stop_loss=0, pausa=0, banca=0.0):
        s.payout, s.gales, s.modo, s.base, s.arq = payout, gales, modo, base, arquivo; s.v = valores(payout, gales, modo, base)
        s.cs, s.sw, s.sl, s.pausa, s.banca = ciclos_sessao, stop_win, stop_loss, pausa, banca
        s.pend = None; s.nivel = 0; s.perdas = 0.0; s.ciclos = s.ganhos = s.perdidos = 0; s.lucro = 0.0; s.entradas = s.acertos = 0; s.seq = s.pior = 0
        s.vela = 0; s.pausa_ate = 0; s.s_c = s.s_g = s.s_p = 0; s.s_l0 = 0.0; s.sessoes = 0; s.quebrou = False; s._avisou = False
    def livre(s):
        if s.pend is not None or s.quebrou: return False
        if s.banca and s.banca + s.lucro < sum(s.v):
            s.quebrou = True; print(f"   BANCA INSUFICIENTE para um ciclo completo (precisa de {sum(s.v):.2f}, restam {s.banca + s.lucro:.2f}). Robô parado."); return False
        return s.vela >= s.pausa_ate
    def abrir(s, acao, texto=""):
        s.pend = acao; s.nivel = 0; s.perdas = 0.0
        print(f"   ENTRADA: {acao} valor {s.v[0]:.2f}  {texto}".rstrip())
    def _fim_ciclo(s, ganhou):
        s.s_c += 1; s.s_g += int(ganhou); s.s_p += int(not ganhou); motivo = ""
        if s.cs and s.s_c >= s.cs: motivo = f"{s.cs} ciclos feitos"
        elif s.sw and s.s_g >= s.sw: motivo = f"STOP WIN ({s.s_g} ciclos ganhos)"
        elif s.sl and s.s_p >= s.sl: motivo = f"STOP LOSS ({s.s_p} ciclos perdidos)"
        if motivo:
            s.sessoes += 1; print(f"   SESSÃO {s.sessoes} ENCERRADA: {motivo} | lucro da sessão {s.lucro - s.s_l0:+.2f}" + (f" | pausa de {s.pausa} velas" if s.pausa else ""))
            s.s_c = s.s_g = s.s_p = 0; s.s_l0 = s.lucro; s.pausa_ate = s.vela + 1 + s.pausa
    def fecha(s, o, c):
        s.vela += 1
        if not s.pend: return
        real = "COMPRA" if c > o else ("VENDA" if c < o else "DOJI"); val = s.v[s.nivel]; s.entradas += 1
        if real == "DOJI": print("   doji: entrada devolvida, ciclo encerrado."); s._log(real, "EMPATE", 0.0); s.pend = None; return
        if real == s.pend:
            ganho = val * s.payout - s.perdas; s.lucro += ganho; s.acertos += 1; s.ciclos += 1; s.ganhos += 1; s.seq = 0
            print(f"   ACERTOU{'' if s.nivel == 0 else ' no GALE ' + str(s.nivel)}: ciclo +{ganho:.2f} | {s.resumo()}"); s._log(real, f"ACERTOU_G{s.nivel}", ganho); s.pend = None; s._fim_ciclo(True); return
        s.perdas += val
        if s.nivel < s.gales:
            s.nivel += 1; s._log(real, f"ERROU_G{s.nivel - 1}", -val)
            print(f"   ERROU -> GALE {s.nivel}: repetir {s.pend} na próxima vela com valor {s.v[s.nivel]:.2f}")
        else:
            s.lucro -= s.perdas; s.ciclos += 1; s.perdidos += 1; s.seq += 1; s.pior = max(s.pior, s.seq); s._log(real, "CICLO_PERDIDO", -s.perdas)
            print(f"   PERDEU O CICLO: -{s.perdas:.2f} | {s.resumo()}"); s.pend = None; s._fim_ciclo(False)
    def resumo(s): return f"ciclos {s.ganhos}/{s.ciclos} ganhos | lucro {s.lucro:+.2f} (em x do valor base) | pior sequência de ciclos perdidos {s.pior}" + (f" | sessões {s.sessoes}" if s.sessoes else "")
    def _log(s, real, res, v):
        try:
            with open(s.arq, "a", newline="") as f: csv.writer(f).writerow([dt.datetime.now().isoformat(timespec="seconds"), s.pend, real, res, round(v, 4)])
        except Exception: pass
