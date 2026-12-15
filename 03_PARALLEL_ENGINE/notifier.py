"""Telegram opcional. Token e chat vem SO de variaveis de ambiente (Colab Secrets): TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID.
Nunca grava o token em arquivo/log; qualquer erro vira texto sem o token e NUNCA derruba o pipeline."""
import json
import os
import time
import urllib.parse
import urllib.request
import bootstrap  # noqa

_last = [0.0]


def configured():
    return bool(os.environ.get("TELEGRAM_BOT_TOKEN") and os.environ.get("TELEGRAM_CHAT_ID"))


def _redact(msg):
    tok = os.environ.get("TELEGRAM_BOT_TOKEN", "")
    return msg.replace(tok, "***") if tok else msg


def send(text, _opener=None):
    """Envia texto (max 3900 caracteres, intervalo minimo 3 s). Retorna (ok, info)."""
    if not configured():
        return False, "telegram nao configurado"
    w = 3.0 - (time.time() - _last[0])
    if w > 0:
        time.sleep(w)
    tok, chat = os.environ["TELEGRAM_BOT_TOKEN"], os.environ["TELEGRAM_CHAT_ID"]
    req = urllib.request.Request(f"https://api.telegram.org/bot{tok}/sendMessage",
                                 urllib.parse.urlencode({"chat_id": chat, "text": text[:3900]}).encode())
    try:
        with (_opener or urllib.request.urlopen)(req, timeout=30) as r:
            ok, info = True, r.read().decode()[:120]
    except Exception as e:  # noqa
        ok, info = False, _redact(repr(e))
    _last[0] = time.time()
    return ok, info


def run_summary_text(run_id, summary, rows, source, quick):
    t = summary["tiers"]
    head = "TESTE RAPIDO (nao vale para aprovar)" if quick else "Resultado do motor"
    lines = [f"XAU QUANT AI - {head}", f"execucao {run_id} | fonte {source}",
             f"testadas {summary['tested_in_sample']} | passaram triagem {summary['passed_screen']} | "
             f"validacao {summary['survived_validation']} | cofre {summary['finalists']}",
             f"faixas: A={t['A']} B={t['B']} C={t['C']} reprovadas={t['REPROVADA']}"]
    for r in rows[:3]:
        if r["tier"] in ("A", "B", "C"):
            lines.append(f"  {r['tier']} {r['hash']} {r['family']} {r['tf']}: cofre {r['vault_trades']} ops, "
                         f"PF {r['vault_pf']:.2f}, t={r['vault_t']}")
    lines.append("Relatorio estatistico apenas; valide no Strategy Tester do MT5 (ticks reais) e em DEMO.")
    return "\n".join(lines)
