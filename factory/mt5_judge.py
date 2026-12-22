"""================================================================================
JUIZ FINAL MT5 — a ultima etapa do funil (auditoria 2026-12-21)
================================================================================
A fabrica inteira (treino, validacao, custo real, qualidade, robustez, ticks,
trava de cauda, holdout, meta) e TRIAGEM: quem passa em tudo ainda e so
CANDIDATO. A aprovacao de verdade e este modulo: o Strategy Tester do
MetaTrader 5, com cada tick baseado em ticks reais da HFM, ano completo,
julgando UM robo por vez com o portao pre-declarado do PACOTE_VALIDACAO_MT5.md
(os numeros vivem em factory/config.py, secao MT5_*).

Como roda dentro do Colab (Linux), sem tela e sem ninguem clicando:
  1) Xvfb cria uma tela virtual; o MT5 roda via Wine, em modo /portable (a
     pasta de dados e a propria pasta de instalacao — e isso que permite
     automatizar). A instalacao REUSA o factory/instalar_mt5.py do repo
     (Wine 11.6 wow64 Kron4ek com SHA256 conferido + mt5setup.exe oficial):
     o Wine 9/10 do apt dispara o anti-depurador do MT5
     (NtRaiseHardError 0x50000018) — achado registrado naquele script.
     Sem ele, cai para o script oficial de Linux da MetaQuotes
     (mt5linux.sh) e, por ultimo, para o instalador silencioso.
  2) O prefixo do Wine fica salvo no Google Drive
     (Meu Drive/Fabrica_de_Robos/mt5_prefix.tar.gz): sessao nova restaura em
     vez de reinstalar do zero; instalacao nova se salva de volta no fim.
  3) O .mq5 do candidato e compilado SEM tela pelo MetaEditor em linha de
     comando (metaeditor64.exe /compile:... /log) — 0 erros ou nem testa.
  4) O teste roda headless: terminal64.exe /portable /config:<ini do testador>
     com ShutdownTerminal=1; o relatorio HTML e lido de volta e vira numeros.
  5) Veredito APROVADO_MT5 / REPROVADO_MT5 gravado em
     factory/aprovados/mt5_verdicts.jsonl (uma linha JSON por robo) e o
     relatorio copiado para factory/aprovados/mt5_reports/ — a celula 5 do
     notebook salva os dois junto com os aprovados da fabrica.

CREDENCIAIS: o terminal precisa do login DEMO da HFM do Felipe para baixar os
ticks reais da HFM. Login/senha/servidor sao lidos SO de variaveis de ambiente
ou dos Secrets do Colab: MT5_LOGIN, MT5_PASSWORD, MT5_SERVER. Nada e escrito
no codigo, nada e impresso no log; o .ini que carrega a senha e apagado ao fim
de cada execucao. Sem as credenciais, o modulo para e diz exatamente o que
falta — ele NAO inventa conta.

FILA OFICIAL (julgar_aprovados): finalistas da fabrica primeiro
(factory/aprovados/*.zip) e, desde 2026-12-21 (ordem do Felipe), quem
passou no HOLDOUT vai DIRETO para o MT5 (factory/aprovados/holdout/*.zip,
melhores primeiro) — cada veredito grava a etapa_origem ("finalista" ou
"holdout"). O portao inclui a meta flexivel: lucro medio >= US$10 por dia
de calendario do periodo e >= 60% dos meses positivos, alem dos itens
classicos. Robos com lucro medio mensal >= 30% do deposito mas
assertividade < 70% entram no REFINO (factory/mt5_refino.py): ate 3
tentativas de afinacao mirando 70-80% de meses positivos; falhou nas 3,
REFINO_DESCARTADO e nunca volta para a fila.

MODO DIAGNOSTICO (julgar_diagnostico): para nao esperar um finalista
completo do funil, julga os quase-finalistas guardados — quem passou no
HOLDOUT (factory/aprovados/holdout/*.zip) e depois os da ROBUSTEZ
(factory/aprovados/robusto_*.zip) — pelo MESMO pipeline. Os vereditos vao
para factory/aprovados/mt5_diagnostico.jsonl com diagnostico=true: provam
que a maquina funciona, mas NAO sao aprovacao e nunca entram em
mt5_verdicts.jsonl.

Uso no notebook: celulas em factory/mt5_cells.md (preparar / julgar / ver).
Uso por linha de comando:  python mt5_judge.py preparar|julgar|diagnostico [n]|vereditos
================================================================================="""
import hashlib, json, os, re, shutil, subprocess, sys, tarfile, tempfile, time, zipfile
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path: sys.path.insert(0, HERE)
import config as fabconfig

CFG = fabconfig.default_cfg()

# ------------------------------------------------------------------ caminhos
# Dois lugares possiveis para o prefixo: o do instalar_mt5.py do repo
# (/content/mt5new/prefix, Wine 11.6 wow64) e o padrao do script oficial da
# MetaQuotes (~/.mt5). _resolve_prefix() adota o que ja tiver o terminal.
ALT_BASE = "/content/mt5new"
ALT_PREFIX = os.path.join(ALT_BASE, "prefix")
ALT_WINE_DIR = os.path.join(ALT_BASE, "wine", "bin")
DEFAULT_PREFIX = os.environ.get("MT5_WINEPREFIX") or os.path.expanduser("~/.mt5")
PREFIX = DEFAULT_PREFIX
MT5_DIR = TERMINAL = METAEDITOR = MQL5_DIR = None


def _set_prefix(p):
    global PREFIX, MT5_DIR, TERMINAL, METAEDITOR, MQL5_DIR
    PREFIX = p
    MT5_DIR = os.path.join(p, "drive_c", "Program Files", "MetaTrader 5")
    TERMINAL = os.path.join(MT5_DIR, "terminal64.exe")
    METAEDITOR = os.path.join(MT5_DIR, "metaeditor64.exe")
    MQL5_DIR = os.path.join(MT5_DIR, "MQL5")


def _prefix_has_terminal(p):
    return os.path.exists(os.path.join(p, "drive_c", "Program Files", "MetaTrader 5", "terminal64.exe"))


def _resolve_prefix():
    if os.environ.get("MT5_WINEPREFIX"): return
    if _prefix_has_terminal(ALT_PREFIX) and not _prefix_has_terminal(PREFIX):
        _set_prefix(ALT_PREFIX)
        log("usando o MT5 instalado pelo instalar_mt5.py (" + ALT_PREFIX + ").")


def _wine_exe(nome):
    """wine/wineserver do build Kron4ek (instalar_mt5.py) se ele existir"""
    cand = os.path.join(ALT_WINE_DIR, nome)
    return cand if os.path.exists(cand) else nome


_set_prefix(DEFAULT_PREFIX)
DRIVE_DIR = "/content/drive/MyDrive/Fabrica_de_Robos"          # mesmo caminho da celula 2 do notebook
DRIVE_BACKUP = os.path.join(DRIVE_DIR, "mt5_prefix.tar.gz")
WORK_DIR = os.path.join(tempfile.gettempdir(), "mt5_judge_work")
APROVADOS_DIR = os.path.join(HERE, "aprovados")
VERDICTS_LOG = os.path.join(APROVADOS_DIR, "mt5_verdicts.jsonl")
STATUS_LOG = os.path.join(APROVADOS_DIR, "mt5_status.json")
DIAG_LOG = os.path.join(APROVADOS_DIR, "mt5_diagnostico.jsonl")
REFINOS_LOG = os.path.join(APROVADOS_DIR, "mt5_refinos.jsonl")   # tentativas de afinacao (factory/mt5_refino.py)
HOLDOUT_DIR = os.path.join(APROVADOS_DIR, "holdout")
REPORTS_DIR = os.path.join(APROVADOS_DIR, "mt5_reports")
DISPLAY = ":99"
SCRIPT_URLS = ["https://download.mql5.com/cdn/web/metaquotes.software.corp/mt5/mt5linux.sh",
               "https://download.terminal.free/cdn/web/metaquotes.software.corp/mt5/mt5linux.sh"]
SETUP_URL = "https://download.mql5.com/cdn/web/metaquotes.software.corp/mt5/mt5setup.exe"
SECRETS_OBRIGATORIOS = ("MT5_LOGIN", "MT5_PASSWORD", "MT5_SERVER")


def log(msg):
    print("[MT5] " + str(msg), flush=True)


def _run(cmd, timeout=600, env=None, cwd=None):
    """roda um comando e devolve (returncode, cauda da saida) sem estourar excecao"""
    try:
        p = subprocess.run(cmd, timeout=timeout, cwd=cwd, env=env,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        return p.returncode, p.stdout.decode("utf-8", "ignore")[-3000:]
    except subprocess.TimeoutExpired:
        return -9, "(tempo esgotado)"
    except Exception as e:
        return -1, repr(e)


def wine_env():
    env = dict(os.environ)
    env.update(WINEPREFIX=PREFIX, WINEARCH="win64", WINEDEBUG="-all", DISPLAY=DISPLAY)
    return env


def _win_path(linux_path):
    """caminho Linux dentro do prefixo -> caminho Windows (C:\\...)"""
    base = os.path.join(PREFIX, "drive_c")
    rel = os.path.relpath(linux_path, base)
    return "C:\\" + rel.replace("/", "\\")


def _apt(pkgs):
    pre = [] if os.geteuid() == 0 else (["sudo"] if shutil.which("sudo") else [])
    _run(pre + ["apt-get", "update", "-qq"], timeout=600)
    rc, out = _run(pre + ["apt-get", "install", "-y", "-qq"] + pkgs, timeout=1800)
    if rc != 0: log("apt-get install " + " ".join(pkgs) + " retornou " + str(rc) + ": " + out[-300:])


# ================================================================== ambiente
def ensure_xvfb():
    """tela virtual: sem display o instalador/terminal do MT5 trava esperando janela"""
    os.environ["DISPLAY"] = DISPLAY
    if not shutil.which("Xvfb"):
        log("instalando Xvfb (tela virtual)...")
        _apt(["xvfb"])
    if not os.path.exists("/tmp/.X11-unix/X" + DISPLAY[1:]):
        subprocess.Popen(["Xvfb", DISPLAY, "-screen", "0", "1280x800x24", "-nolisten", "tcp"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        time.sleep(3)
    log("tela virtual ativa em " + DISPLAY)


def terminal_ok():
    return os.path.exists(TERMINAL) and os.path.exists(METAEDITOR)


def restore_prefix():
    """restaura o prefixo do Wine salvo no Drive (instalacao + login ja feitos)"""
    if terminal_ok() or not os.path.exists(DRIVE_BACKUP): return False
    log("restaurando o MT5 do Drive (" + DRIVE_BACKUP + ")...")
    try:
        with tarfile.open(DRIVE_BACKUP, "r:gz") as t: t.extractall(os.path.dirname(PREFIX))
    except Exception as e:
        log("falha ao restaurar do Drive: " + repr(e)); return False
    ok = terminal_ok()
    log("restauracao " + ("ok — terminal encontrado." if ok else "terminou mas o terminal nao apareceu; vou instalar do zero."))
    return ok


def save_prefix():
    """salva o prefixo do Wine no Drive para a proxima sessao nao reinstalar"""
    if not os.path.isdir("/content/drive/MyDrive"): 
        log("Drive nao montado — prefixo nao foi salvo (monte o Drive na celula 2)."); return False
    os.makedirs(DRIVE_DIR, exist_ok=True)
    tmp = DRIVE_BACKUP + ".tmp"
    log("salvando o prefixo do MT5 no Drive (pode demorar: ~1-2 GB)...")
    try:
        with tarfile.open(tmp, "w:gz") as t: t.add(PREFIX, arcname=os.path.basename(PREFIX))
        os.replace(tmp, DRIVE_BACKUP)
    except Exception as e:
        log("falha ao salvar o prefixo: " + repr(e)); return False
    log("prefixo salvo em " + DRIVE_BACKUP)
    return True


def _download(url, dest):
    import urllib.request
    try:
        urllib.request.urlretrieve(url, dest); return os.path.exists(dest) and os.path.getsize(dest) > 10000
    except Exception as e:
        log("download falhou (" + url + "): " + repr(e)); return False


def install_mt5():
    """ordem de tentativa: (0) o instalar_mt5.py do repo — Wine 11.6 wow64
    Kron4ek com SHA256 conferido, o caminho comprovado no Colab (o Wine do
    apt dispara o anti-depurador do MT5); (1) o script oficial de Linux da
    MetaQuotes; (2) o mt5setup.exe em modo silencioso"""
    instalador = os.path.join(HERE, "instalar_mt5.py")
    if os.path.exists(instalador):
        log("rodando o instalar_mt5.py do repo (Wine 11.6 wow64 + mt5setup oficial)...")
        rc, out = _run([sys.executable, instalador], timeout=1800, env=wine_env())
        _set_prefix(ALT_PREFIX)
        if terminal_ok(): return True
        log("instalar_mt5.py terminou (rc=" + str(rc) + ") sem terminal em " + ALT_PREFIX + " — tentando os outros caminhos. Fim da saida: " + out[-300:])
        _set_prefix(DEFAULT_PREFIX)
    env = wine_env()
    script = "/tmp/mt5linux.sh"
    for url in SCRIPT_URLS:
        if _download(url, script): break
    else:
        raise RuntimeError("nao consegui baixar o script oficial de instalacao do MT5 (mt5linux.sh). Verifique a internet do Colab.")
    log("rodando o script oficial da MetaQuotes (instala Wine + MT5; pode levar 10-25 min)...")
    _run(["bash", script], timeout=1800, env=env)
    if terminal_ok(): return True
    log("o script oficial nao concluiu a instalacao do terminal (instalador grafico sem tela). Tentando o instalador silencioso...")
    if not shutil.which("wine"): _apt(["wine64", "wine"])
    setup = "/tmp/mt5setup.exe"
    if not _download(SETUP_URL, setup): raise RuntimeError("nao consegui baixar o mt5setup.exe.")
    _run([_wine_exe("wine"), setup, "/auto"], timeout=1200, env=env)
    if terminal_ok(): return True
    raise RuntimeError("o MT5 nao foi instalado: terminal64.exe nao apareceu em " + MT5_DIR +
                       ". Rode a celula de preparacao de novo; se persistir, instale uma vez com tela (Xvfb + VNC) e salve o prefixo no Drive.")


def prepare_environment():
    """idempotente: tela virtual -> restaura do Drive OU instala -> salva no Drive"""
    _set_status("preparando")
    try:
        ok = _prepare_environment()
    except Exception:
        _set_status("erro")
        raise
    _set_status("aguardando")
    return ok


def _prepare_environment():
    _resolve_prefix()
    ensure_xvfb()
    if terminal_ok():
        log("MT5 ja instalado neste runtime — nada a preparar.")
        return True
    if not restore_prefix():
        install_mt5()
        save_prefix()
    log("ambiente pronto: " + TERMINAL)
    return True


# ================================================================== credenciais
class CredenciaisAusentes(Exception):
    pass


def _secret(nome):
    v = os.environ.get(nome)
    if v: return v
    try:
        from google.colab import userdata
        v = userdata.get(nome)
        return v or None
    except Exception:
        return None


def get_credentials():
    """le MT5_LOGIN / MT5_PASSWORD / MT5_SERVER de env ou Secrets — nunca imprime os valores"""
    sec = {n: _secret(n) for n in SECRETS_OBRIGATORIOS}
    faltando = [n for n, v in sec.items() if not v]
    if faltando:
        raise CredenciaisAusentes(
            "FALTAM CREDENCIAIS DA CONTA DEMO HFM — o juiz nao roda sem elas.\n"
            "Crie nos Secrets do Colab (icone de chave a esquerda do notebook) OU como variaveis de ambiente:\n"
            "  MT5_LOGIN    = numero da conta DEMO HFM\n"
            "  MT5_PASSWORD = senha dessa conta\n"
            "  MT5_SERVER   = servidor da conta (ex.: o nome que aparece no seu MT5, tipo HFM-Demo)\n"
            "Faltando: " + ", ".join(faltando) + ". Nada foi inventado nem adivinhado — sao os dados da SUA conta demo.")
    return sec


def warmup_login(sec):
    """abre o terminal uma vez com a conta demo para autenticar e baixar o
    historico do servidor; melhor esforco — o teste em si tambem sincroniza.
    O .ini com a senha e apagado no fim, aconteca o que acontecer."""
    ini = os.path.join(MT5_DIR, "judge_login.ini")
    with open(ini, "w", encoding="utf-8") as f:
        f.write("[StartUp]\nLogin=" + str(sec["MT5_LOGIN"]) + "\nPassword=" + str(sec["MT5_PASSWORD"]) +
                "\nServer=" + str(sec["MT5_SERVER"]) + "\nSymbol=" + str(CFG["mt5_symbol"]) + "\nPeriod=" + str(CFG["mt5_timeframe"]) + "\n")
    try:
        log("abrindo o terminal para autenticar na conta demo e sincronizar o historico (ate ~3 min)...")
        p = subprocess.Popen([_wine_exe("wine"), TERMINAL, "/portable", "/config:judge_login.ini"],
                             cwd=MT5_DIR, env=wine_env(), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(36):
            time.sleep(5)
            if p.poll() is not None: break
    except Exception as e:
        log("warmup de login nao concluiu (" + repr(e) + ") — seguindo para o teste, que tambem sincroniza.")
    finally:
        _kill_wine()
        try: os.remove(ini)
        except OSError: pass


def _kill_wine():
    _run([_wine_exe("wineserver"), "-k"], timeout=60, env=wine_env())
    time.sleep(2)


# ================================================================== candidato
def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for bloco in iter(lambda: f.read(1 << 20), b""): h.update(bloco)
    return h.hexdigest()


def stage_zip(zip_path):
    """extrai o zip do robo aprovado (ea_zip da fabrica) e devolve os arquivos.
    Estrutura esperada do zip: Experts/Fab_<rid>.mq5, Include/*.mqh,
    Fab_<rid>.set (UTF-16) e Fab_<rid>_utf8.set, <nome>.json, RELATORIO.txt"""
    dest = os.path.join(WORK_DIR, "zip_" + _sha256(zip_path)[:12])
    if os.path.isdir(dest): shutil.rmtree(dest)
    os.makedirs(dest)
    with zipfile.ZipFile(zip_path) as z: z.extractall(dest)
    mq5 = None; conj = None; includes = []
    for raiz, _dirs, arqs in os.walk(dest):
        for a in arqs:
            p = os.path.join(raiz, a)
            if a.endswith(".mq5"): mq5 = p
            elif a.endswith(".mqh"): includes.append(p)
            elif a.endswith(".set") and not a.endswith("_utf8.set"): conj = p
    if not mq5: raise RuntimeError("zip sem .mq5: " + zip_path)
    if not conj: raise RuntimeError("zip sem .set: " + zip_path)
    nome = os.path.splitext(os.path.basename(mq5))[0]
    return dict(nome=nome, mq5=mq5, set=conj, includes=includes, origem=zip_path)


def stage_to_terminal(cand):
    """copia EA + Includes + .set para dentro do MT5 (modo /portable: a pasta
    de dados e a propria instalacao) e devolve o nome do EA"""
    os.makedirs(os.path.join(MQL5_DIR, "Experts"), exist_ok=True)
    os.makedirs(os.path.join(MQL5_DIR, "Include"), exist_ok=True)
    os.makedirs(os.path.join(MQL5_DIR, "Profiles", "Tester"), exist_ok=True)
    shutil.copy(cand["mq5"], os.path.join(MQL5_DIR, "Experts", cand["nome"] + ".mq5"))
    for inc in cand["includes"]:
        shutil.copy(inc, os.path.join(MQL5_DIR, "Include", os.path.basename(inc)))
    shutil.copy(cand["set"], os.path.join(MQL5_DIR, "Profiles", "Tester", cand["nome"] + ".set"))
    return cand["nome"]


def compile_ea(nome):
    """compila SEM tela pelo MetaEditor em linha de comando. Exige 0 erros."""
    alvo = os.path.join(MQL5_DIR, "Experts", nome + ".mq5")
    ex5 = os.path.join(MQL5_DIR, "Experts", nome + ".ex5")
    logf = os.path.join(WORK_DIR, nome + "_compile.log")
    if os.path.exists(ex5): os.remove(ex5)
    if os.path.exists(logf): os.remove(logf)
    if not os.path.exists(METAEDITOR):
        raise RuntimeError("metaeditor64.exe nao encontrado em " + MT5_DIR + " — a compilacao headless exige o MetaEditor da instalacao.")
    rc, _out = _run([_wine_exe("wine"), METAEDITOR, "/compile:" + _win_path(alvo), "/log:" + _win_path(logf)],
                    timeout=300, env=wine_env(), cwd=MT5_DIR)
    texto = ""
    if os.path.exists(logf):
        bruto = open(logf, "rb").read()
        for enc in ("utf-16", "utf-8"):
            try: texto = bruto.decode(enc); break
            except Exception: continue
    m = re.search(r"(\d+)\s+errors?,\s*(\d+)\s+warnings?", texto)
    erros = int(m.group(1)) if m else None
    if erros is None:
        raise RuntimeError("o MetaEditor nao produziu o resumo de compilacao de " + nome + " (rc=" + str(rc) + "). Fim do log: " + texto[-400:])
    if erros > 0 or not os.path.exists(ex5):
        raise RuntimeError("compilacao de " + nome + " com " + str(erros) + " erro(s) — o robo volta para a fabrica, nao se conserta na mao. Log: " + texto[-600:])
    log("compilado: " + nome + ".ex5 (0 erros" + (", " + m.group(2) + " warnings)" if m else ")"))
    return True


# ================================================================== o teste
def write_tester_ini(nome, sec, de=None, ate=None):
    """o .ini do Strategy Tester: XAUUSD M5, cada tick baseado em ticks reais
    (Model=4), ano completo da config, deposito/alavancagem da config,
    otimizacao desligada, relatorio em arquivo e terminal se desligando no fim.
    A senha vai SO neste arquivo temporario, apagado depois do teste.
    de/ate (opcional): outro periodo de teste (o otimizador usa para validar
    os passes no periodo de validacao, sem tocar no periodo do juiz)."""
    rel = nome + "_report"
    ini = os.path.join(MT5_DIR, "judge_tester.ini")
    linhas = ["[Tester]",
              "Expert=" + nome + ".ex5",
              "ExpertParameters=" + nome + ".set",
              "Symbol=" + str(CFG["mt5_symbol"]),
              "Period=" + str(CFG["mt5_timeframe"]),
              "Model=4",
              "FromDate=" + str(de or CFG["mt5_from"]),
              "ToDate=" + str(ate or CFG["mt5_to"]),
              "ForwardMode=0",
              "Deposit=" + str(int(float(CFG["mt5_deposit"]))),
              "Currency=" + str(CFG["mt5_currency"]),
              "Leverage=" + str(CFG["mt5_leverage"]),
              "ExecutionMode=0",
              "Optimization=0",
              "Report=" + rel,
              "ReplaceReport=1",
              "ShutdownTerminal=1",
              "Login=" + str(sec["MT5_LOGIN"]),
              "Password=" + str(sec["MT5_PASSWORD"]),
              "Server=" + str(sec["MT5_SERVER"]),
              ""]
    with open(ini, "w", encoding="utf-8") as f: f.write("\n".join(linhas))
    return ini, rel


def run_tester(nome, sec, de=None, ate=None):
    """roda o teste headless e devolve o caminho do relatorio HTML ja copiado
    para factory/aprovados/mt5_reports/. de/ate: periodo alternativo (ver
    write_tester_ini)."""
    ini, rel = write_tester_ini(nome, sec, de=de, ate=ate)
    try:
        for ext in (".htm", ".html"):
            antigo = os.path.join(MT5_DIR, rel + ext)
            if os.path.exists(antigo): os.remove(antigo)
        log("rodando o teste-juiz de " + nome + " (" + str(CFG["mt5_from"]) + " a " + str(CFG["mt5_to"]) +
            ", cada tick baseado em ticks reais; pode levar muitos minutos)...")
        rc, _out = _run([_wine_exe("wine"), TERMINAL, "/portable", "/config:judge_tester.ini"],
                        timeout=int(fabconfig.MT5_TEST_TIMEOUT_MIN) * 60, env=wine_env(), cwd=MT5_DIR)
        _kill_wine()
        for ext in (".htm", ".html"):
            achado = os.path.join(MT5_DIR, rel + ext)
            if os.path.exists(achado):
                os.makedirs(REPORTS_DIR, exist_ok=True)
                destino = os.path.join(REPORTS_DIR, rel + ext)
                shutil.copy(achado, destino)
                log("relatorio do testador: " + destino)
                return destino
        raise RuntimeError("o testador terminou (rc=" + str(rc) + ") sem gerar o relatorio " + rel +
                           ".htm — causas provaveis: login nao autenticou, simbolo " + str(CFG["mt5_symbol"]) +
                           " nao existe nesse servidor, ou nao ha ticks reais baixados para o periodo.")
    finally:
        try: os.remove(ini)          # o .ini carrega a senha: nunca fica no disco
        except OSError: pass


# ================================================================== relatorio e portao
def _num(txt):
    """'1 234.56' / '1.234,56' / '-42.5' -> float"""
    if txt is None: return None
    t = str(txt).replace(" ", "").replace("\xa0", "").replace("−", "-").strip()
    if not t: return None
    if "," in t and "." in t: t = t.replace(",", "")
    elif "," in t: t = t.replace(",", ".")
    try: return float(t)
    except ValueError: return None


def parse_report(path):
    """le o HTML do Strategy Tester e extrai as metricas do portao + o lucro
    por mes (das operacoes fechadas, para a concentracao mensal)"""
    bruto = open(path, "rb").read()
    if bruto[:2] in (b"\xff\xfe", b"\xfe\xff"): html = bruto.decode("utf-16", "ignore")
    else:
        try: html = bruto.decode("utf-8")
        except Exception: html = bruto.decode("utf-16", "ignore")
    texto = re.sub(r"<[^>]+>", " ", html)
    texto = re.sub(r"\s+", " ", texto)

    def depois(rotulo, padrao):
        m = re.search(re.escape(rotulo) + r"\s*:?\s*" + padrao, texto)
        return m.group(1) if m else None

    lucro = _num(depois("Total Net Profit", r"(-?[\d\s\xa0.,]+)"))
    pf = _num(depois("Profit Factor", r"([\d\s\xa0.,]+)"))
    trades = depois("Total Trades", r"(\d+)")
    dd_txt = depois("Equity Drawdown Maximal", r"[^()]*\(\s*([\d\s\xa0.,]+)\s*%")
    dd_pct = _num(dd_txt)
    if dd_pct is None:  # alguns relatorios trazem "Relative Drawdown" no lugar
        dd_pct = _num(depois("Equity Drawdown Relative", r"[\d\s\xa0.,]+\s*%\s*\(\s*(-?[\d\s\xa0.,]+)"))

    por_mes = {}
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", html, flags=re.S | re.I):
        cel = [re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", c)).strip()
               for c in re.findall(r"<td[^>]*>(.*?)</td>", tr, flags=re.S | re.I)]
        if len(cel) < 11: continue
        if not re.match(r"\d{4}\.\d{2}\.\d{2} \d{2}:\d{2}", cel[0]): continue
        if not cel[4].lower().startswith("out"): continue          # so fechamentos contam lucro
        ganho = _num(cel[9])
        if ganho is None: continue
        mes = cel[0][:7]
        por_mes[mes] = por_mes.get(mes, 0.0) + ganho
    maior_mes_pct = None
    if por_mes and lucro and lucro > 0:
        maior_mes_pct = max(por_mes.values()) / lucro * 100.0
    # assertividade mensal: % dos meses COM operacao fechada que fecharam > 0
    meses_pos_pct = None
    if por_mes:
        meses_pos_pct = round(100.0 * sum(1 for v in por_mes.values() if v > 0) / len(por_mes), 1)
    # lucro medio por dia: ESCOLHA DOCUMENTADA — dias de CALENDARIO do
    # periodo do teste, lidos do proprio relatorio (o cabecalho traz
    # "Period: M5 (AAAA.MM.DD - AAAA.MM.DD)"); se o relatorio nao trouxer,
    # cai para o periodo da config e, por ultimo, para os meses das
    # operacoes. (Dias de calendario, nao dias uteis: e a regua mais
    # conservadora para o piso de US$/dia da meta flexivel.)
    dias_periodo = None
    mp = re.search(r"\((\d{4})\.(\d{2})\.(\d{2})\s*-\s*(\d{4})\.(\d{2})\.(\d{2})\)", texto)
    try:
        if mp:
            d0 = datetime(int(mp.group(1)), int(mp.group(2)), int(mp.group(3)))
            d1 = datetime(int(mp.group(4)), int(mp.group(5)), int(mp.group(6)))
        else:
            f0 = str(CFG["mt5_from"]).split("."); f1 = str(CFG["mt5_to"]).split(".")
            d0 = datetime(int(f0[0]), int(f0[1]), int(f0[2])); d1 = datetime(int(f1[0]), int(f1[1]), int(f1[2]))
        dias_periodo = (d1 - d0).days + 1
    except Exception:
        if por_mes:
            chaves = sorted(por_mes)
            a = chaves[0].split("."); b = chaves[-1].split(".")
            try:
                d0 = datetime(int(a[0]), int(a[1]), 1)
                d1 = datetime(int(b[0]) + (1 if int(b[1]) == 12 else 0), 1 if int(b[1]) == 12 else int(b[1]) + 1, 1) - __import__("datetime").timedelta(days=1)
                dias_periodo = (d1 - d0).days + 1
            except Exception:
                dias_periodo = None
    lucro_dia_medio = round(lucro / dias_periodo, 3) if (lucro is not None and dias_periodo) else None
    return dict(lucro=lucro, pf=pf, dd_pct=dd_pct,
                trades=int(trades) if trades else None,
                maior_mes_pct=maior_mes_pct,
                meses_pos_pct=meses_pos_pct, n_meses=len(por_mes),
                dias_periodo=dias_periodo, lucro_dia_medio=lucro_dia_medio,
                por_mes={k: round(v, 2) for k, v in sorted(por_mes.items())})


def apply_gate(m):
    """o portao pre-declarado do PACOTE_VALIDACAO_MT5.md — TODOS os itens.
    Mexeu na regua depois de ver o resultado = teste invalido."""
    itens = {}
    itens["lucro_positivo"] = (m["lucro"] is not None and m["lucro"] > float(CFG["mt5_gate_profit_min"]),
                               "lucro " + str(m["lucro"]) + " (exige > " + str(CFG["mt5_gate_profit_min"]) + ")")
    itens["pf"] = (m["pf"] is not None and m["pf"] >= float(CFG["mt5_gate_pf_min"]),
                   "PF " + str(m["pf"]) + " (exige >= " + str(CFG["mt5_gate_pf_min"]) + ")")
    itens["dd"] = (m["dd_pct"] is not None and m["dd_pct"] <= float(CFG["mt5_gate_dd_max_pct"]),
                   "DD " + str(m["dd_pct"]) + "% (exige <= " + str(CFG["mt5_gate_dd_max_pct"]) + "%)")
    itens["trades"] = (m["trades"] is not None and m["trades"] >= int(CFG["mt5_gate_trades_min"]),
                       str(m["trades"]) + " operacoes (exige >= " + str(CFG["mt5_gate_trades_min"]) + ")")
    itens["concentracao_mensal"] = (m["maior_mes_pct"] is not None and m["maior_mes_pct"] <= float(CFG["mt5_gate_month_max_pct"]),
                                    "maior mes " + (("%.1f%%" % m["maior_mes_pct"]) if m["maior_mes_pct"] is not None else "nao medido") +
                                    " do lucro (exige <= " + str(CFG["mt5_gate_month_max_pct"]) + "%)")
    itens["lucro_dia_medio"] = (m.get("lucro_dia_medio") is not None and m["lucro_dia_medio"] >= float(CFG["mt5_gate_dia_min"]),
                                "lucro/dia " + str(m.get("lucro_dia_medio")) + " (exige >= " + str(CFG["mt5_gate_dia_min"]) +
                                " US$/dia de calendario — meta flexivel)")
    itens["meses_positivos"] = (m.get("meses_pos_pct") is not None and m["meses_pos_pct"] >= float(CFG["mt5_gate_meses_pos_min_pct"]),
                                "meses+ " + (("%.1f%%" % m["meses_pos_pct"]) if m.get("meses_pos_pct") is not None else "nao medido") +
                                " (exige >= " + str(CFG["mt5_gate_meses_pos_min_pct"]) + "% — assertividade da meta flexivel)")
    aprov = all(ok for ok, _d in itens.values())
    return aprov, {k: {"passou": bool(ok), "detalhe": d} for k, (ok, d) in itens.items()}


def _append_verdict(rec):
    os.makedirs(APROVADOS_DIR, exist_ok=True)
    with open(VERDICTS_LOG, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def _append_diag(rec):
    os.makedirs(APROVADOS_DIR, exist_ok=True)
    with open(DIAG_LOG, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def _already_judged():
    feitos = {}
    if os.path.exists(VERDICTS_LOG):
        for linha in open(VERDICTS_LOG, encoding="utf-8"):
            try: r = json.loads(linha)
            except Exception: continue
            if r.get("veredito") in ("APROVADO_MT5", "REPROVADO_MT5", "REFINO_DESCARTADO") and r.get("sha256"):
                feitos[r["sha256"]] = r["veredito"]
    return feitos


def _refino_descartados():
    """hashes de robos descartados apos 3 tentativas de refino
    (mt5_refinos.jsonl, gravado por factory/mt5_refino.py): NUNCA voltam
    para a fila do juiz."""
    out = set()
    if os.path.exists(REFINOS_LOG):
        for linha in open(REFINOS_LOG, encoding="utf-8"):
            try: r = json.loads(linha)
            except Exception: continue
            if r.get("resultado") == "REFINO_DESCARTADO" and r.get("sha256"):
                out.add(r["sha256"])
    return out


# ================================================================== status p/ o painel
def _verdict_records():
    recs = []
    if os.path.exists(VERDICTS_LOG):
        for linha in open(VERDICTS_LOG, encoding="utf-8"):
            try: recs.append(json.loads(linha))
            except Exception: continue
    return recs


def _diag_records():
    recs = []
    if os.path.exists(DIAG_LOG):
        for linha in open(DIAG_LOG, encoding="utf-8"):
            try: recs.append(json.loads(linha))
            except Exception: continue
    return recs


def _queue_count():
    """candidatos oficiais ainda sem veredito final do MT5: finalistas da
    pasta principal + quem passou no HOLDOUT (subpasta), menos os ja
    julgados e os descartados no refino (ERRO_MT5 nao conta como julgado:
    pode ser julgado de novo)"""
    feitos = _already_judged(); desc = _refino_descartados()
    n = 0
    for c in _official_candidates():
        if c["sha"] not in feitos and c["sha"] not in desc: n += 1
    return n


def _set_status(estado, robo_atual=None, etapa=None, extra=None):
    """mantem factory/aprovados/mt5_status.json atualizado para o painel
    (server.py le o arquivo a cada atualizacao e mostra o cartao do juiz).
    NUNCA pode quebrar o julgamento: qualquer falha aqui e engolida."""
    try:
        recs = _verdict_records()
        ult = None
        if recs:
            r = recs[-1]; m = r.get("metricas") or {}
            ult = dict(robo=r.get("robo"), veredito=r.get("veredito"), lucro=m.get("lucro"),
                       pf=m.get("pf"), dd=m.get("dd_pct"), trades=m.get("trades"), quando=r.get("ts"))
        drecs = _diag_records()
        udiag = None
        if drecs:
            r = drecs[-1]
            udiag = dict(robo=r.get("robo"), veredito=r.get("veredito"), quando=r.get("ts"))
        st = dict(estado=estado, robo_atual=robo_atual, etapa=etapa,
                  desde=datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
                  fila=_queue_count(), julgados=len(recs),
                  aprovados_mt5=sum(1 for r in recs if r.get("veredito") == "APROVADO_MT5"),
                  reprovados_mt5=sum(1 for r in recs if r.get("veredito") == "REPROVADO_MT5"),
                  erros_mt5=sum(1 for r in recs if r.get("veredito") == "ERRO_MT5"),
                  ultimo_veredito=ult, ultimo_diagnostico=udiag)
        if extra: st.update(extra)
        os.makedirs(APROVADOS_DIR, exist_ok=True)
        tmp = STATUS_LOG + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f: json.dump(st, f, ensure_ascii=False)
        os.replace(tmp, STATUS_LOG)
    except Exception:
        pass


# ================================================================== julgamento
def _try_acquire_judge_lock():
    """trava de processo unico: no modo junto (celula 12) o loop continuo e a
    celula 10 podem chamar o juiz ao mesmo tempo, e rodar a celula 12 duas
    vezes sobe dois loops. Sem trava, dois juizes disputam o mesmo prefixo
    Wine/MT5 e o mesmo mt5_verdicts.jsonl. Devolve o fd da trava, ou None se
    outro juiz ja esta julgando (neste caso este ciclo e pulado)."""
    try:
        import fcntl
    except ImportError:
        return -1                      # sem fcntl (nao e Linux): segue sem trava
    caminho = os.path.join(tempfile.gettempdir(), "mt5_judge.lock")
    fd = os.open(caminho, os.O_CREAT | os.O_RDWR, 0o644)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(fd)
        return None
    return fd


def _release_judge_lock(fd):
    if fd is None or fd < 0:
        return
    try:
        import fcntl
        fcntl.flock(fd, fcntl.LOCK_UN)
    except Exception:
        pass
    os.close(fd)


def judge_candidate(cand, sec, diagnostico=None):
    """julga UM candidato ja preparado (dict de stage_zip) e grava o veredito.
    Com diagnostico="holdout"|"robustez" e o MODO DIAGNOSTICO: mesmo pipeline
    (compila -> testador -> relatorio -> portao), mas o veredito vai para
    mt5_diagnostico.jsonl com diagnostico=true — NUNCA para mt5_verdicts.jsonl
    e nunca conta como aprovacao; e so a prova de fumaca da maquina."""
    nome = cand["nome"]
    rec = dict(ts=datetime.now().strftime("%Y-%m-%d %H:%M:%S"), robo=nome,
               origem=cand.get("origem"), etapa_origem=diagnostico or cand.get("etapa_origem"),
               sha256=_sha256(cand["origem"]) if cand.get("origem") else None,
               simbolo=CFG["mt5_symbol"], timeframe=CFG["mt5_timeframe"],
               periodo=str(CFG["mt5_from"]) + " a " + str(CFG["mt5_to"]),
               deposito=CFG["mt5_deposit"], alavancagem=CFG["mt5_leverage"],
               cobertura_ticks="nao medida automaticamente — confira a cobertura no Diario do testador (PACOTE_VALIDACAO_MT5.md, passo 3)")
    if diagnostico:
        rec.update(diagnostico=True, etapa_origem=diagnostico)
        if cand.get("spec_hash"): rec["spec_hash"] = cand["spec_hash"]
    try:
        stage_to_terminal(cand)
        _set_status("julgando", robo_atual=nome, etapa="compilando")
        compile_ea(nome)
        _set_status("julgando", robo_atual=nome, etapa="testando")
        relatorio = run_tester(nome, sec)
        m = parse_report(relatorio)
        aprov, itens = apply_gate(m)
        rec.update(metricas=m, portao=itens, relatorio=relatorio,
                   veredito="APROVADO_MT5" if aprov else "REPROVADO_MT5")
        log(nome + ": " + rec["veredito"] + " — lucro " + str(m["lucro"]) + ", PF " + str(m["pf"]) +
            ", DD " + str(m["dd_pct"]) + "%, trades " + str(m["trades"]) +
            ", maior mes " + (("%.1f%%" % m["maior_mes_pct"]) if m["maior_mes_pct"] is not None else "n/d"))
    except Exception as e:
        rec.update(veredito="ERRO_MT5", erro=str(e))
        log(nome + ": ERRO_MT5 — " + str(e))
    if diagnostico:
        _append_diag(rec)
    else:
        _append_verdict(rec)
    _set_status("julgando", robo_atual=nome)      # painel: contadores e ultimo veredito frescos
    return rec


def judge_zip(zip_path, sec=None):
    _resolve_prefix()
    sec = sec or get_credentials()
    return judge_candidate(stage_zip(zip_path), sec)


def judge_approved():
    """julga todos os aprovados da fabrica (a penultima etapa do funil) que
    ainda nao tem veredito do MT5. E a funcao que a celula do juiz chama.
    Um juiz por vez: se outro processo ja esta julgando (loop da celula 12
    duplicado, ou celula 10 junto com o loop), este ciclo e pulado."""
    fd = _try_acquire_judge_lock()
    if fd is None:
        log("outro juiz MT5 ja esta julgando — pulando este ciclo (um juiz por vez).")
        return []
    try:
        return _judge_approved_locked()
    finally:
        _release_judge_lock(fd)


def _judge_approved_locked():
    try:
        return _judge_approved_run()
    except Exception:
        _set_status("erro")
        raise


def _zip_info(zpath):
    """le o .json de dentro do zip da fabrica: devolve (daily US$/dia
    registrado, hash da spec) — usados para ordenar a fila e deduplicar."""
    daily, spec_hash = 0.0, None
    try:
        with zipfile.ZipFile(zpath) as z:
            for n in z.namelist():
                if n.endswith(".json") and "/" not in n:
                    r = json.loads(z.read(n).decode("utf-8", "ignore"))
                    d = r.get("daily")
                    if isinstance(d, (int, float)): daily = float(d)
                    if isinstance(r.get("spec"), dict):
                        spec_hash = hashlib.sha256(json.dumps(r["spec"], sort_keys=True, default=str).encode("utf-8")).hexdigest()
                    break
    except Exception:
        pass
    return daily, spec_hash


def _official_candidates():
    """a fila OFICIAL do juiz, em ordem de julgamento:
    1) FINALISTAS: factory/aprovados/*.zip — passaram no funil inteiro da
       fabrica (etapa_origem="finalista");
    2) HOLDOUT: factory/aprovados/holdout/*.zip — quem passou no HOLDOUT
       vai DIRETO para o MT5 (Felipe, 2026-12-21), melhores primeiro pelo
       US$/dia registrado dentro do zip (etapa_origem="holdout").
    Devolve [{zip, etapa_origem, daily, sha}]."""
    out = []
    if os.path.isdir(APROVADOS_DIR):
        for f in sorted(os.listdir(APROVADOS_DIR)):
            if f.endswith(".zip"):
                zp = os.path.join(APROVADOS_DIR, f)
                out.append(dict(zip=zp, etapa_origem="finalista", daily=0.0, sha=_sha256(zp)))
    if os.path.isdir(HOLDOUT_DIR):
        linha = []
        for f in os.listdir(HOLDOUT_DIR):
            if f.endswith(".zip"):
                zp = os.path.join(HOLDOUT_DIR, f)
                daily, _sh = _zip_info(zp)
                linha.append(dict(zip=zp, etapa_origem="holdout", daily=daily, sha=_sha256(zp)))
        out.extend(sorted(linha, key=lambda c: (-c["daily"], os.path.basename(c["zip"]))))
    return out


def _judge_approved_run():
    prepare_environment()
    try:
        sec = get_credentials()
    except CredenciaisAusentes as e:
        _set_status("erro")
        print(str(e)); return []
    warmup_login(sec)
    _set_status("aguardando")
    feitos = _already_judged(); desc = _refino_descartados()
    cands = _official_candidates()
    if not cands:
        log("nenhum candidato aguardando o juiz (sem .zip em factory/aprovados nem em factory/aprovados/holdout).")
        _set_status("aguardando")
        return []
    resultados = []
    for c in cands:
        z = os.path.basename(c["zip"])
        if c["sha"] in desc:
            log(z + ": descartado apos 3 tentativas de refino — nunca volta para a fila.")
            continue
        if c["sha"] in feitos:
            log(z + ": ja julgado (" + feitos[c["sha"]] + ") — pulando. Quem ja foi julgado nao e re-julgado com a mesma regua.")
            continue
        log("julgando " + z + " (origem: " + c["etapa_origem"] + ") ...")
        cand = stage_zip(c["zip"]); cand["etapa_origem"] = c["etapa_origem"]
        rec = judge_candidate(cand, sec)
        resultados.append(rec)
        feitos[c["sha"]] = rec.get("veredito")
        try:                                   # refino (afinar): so dispara no gatilho de config; nunca quebra o julgamento
            import mt5_refino
            r2 = mt5_refino.talvez_afinar(rec, cand, sec)
            if r2: resultados.append(r2)
        except Exception as e:
            log("refino de " + str(rec.get("robo")) + " falhou (o veredito oficial fica valendo): " + str(e))
    save_prefix()          # guarda tambem o estado logado/historico baixado para a proxima sessao
    _set_status("aguardando")
    return resultados


# ================================================================== modo diagnostico
def _diag_candidates():
    """quase-finalistas que a fabrica ja guardou, melhores primeiro:
    1) HOLDOUT: factory/aprovados/holdout/*.zip — o zip completo que a propria
       fabrica grava de TODO robo que passa no holdout (engine.zip_of), numa
       subpasta que o juiz oficial nao varre;
    2) ROBUSTEZ: factory/aprovados/robusto_*.zip — salvos pela fabrica ao
       passar na robustez (o .json irmao traz o veredito da fabrica).
    Dentro de cada grupo, maior US$/dia (o daily do relatorio dentro do zip)
    primeiro. Devolve [{zip, etapa, daily, sha, spec_hash}]."""
    grupos = []
    if os.path.isdir(HOLDOUT_DIR):
        grupos.append(("holdout", [os.path.join(HOLDOUT_DIR, f) for f in os.listdir(HOLDOUT_DIR) if f.endswith(".zip")]))
    if os.path.isdir(APROVADOS_DIR):
        grupos.append(("robustez", [os.path.join(APROVADOS_DIR, f) for f in os.listdir(APROVADOS_DIR)
                                    if f.startswith("robusto_") and f.endswith(".zip")]))
    out = []
    for etapa, zips in grupos:
        linha = []
        for zp in zips:
            daily, spec_hash = _zip_info(zp)
            linha.append(dict(zip=zp, etapa=etapa, daily=daily, sha=_sha256(zp), spec_hash=spec_hash))
        out.extend(sorted(linha, key=lambda c: (-c["daily"], os.path.basename(c["zip"]))))
    return out


def _diag_done():
    """hashes (do zip e da spec) ja diagnosticados com veredito final.
    ERRO_MT5 nao entra: o teste nem aconteceu, pode tentar de novo —
    mesma convencao do juiz oficial."""
    shas, specs = set(), set()
    for r in _diag_records():
        if r.get("veredito") in ("APROVADO_MT5", "REPROVADO_MT5"):
            if r.get("sha256"): shas.add(r["sha256"])
            if r.get("spec_hash"): specs.add(r["spec_hash"])
    return shas, specs


def julgar_diagnostico(limite=3):
    """MODO DIAGNOSTICO (teste de fumaca): julga no MT5 os quase-finalistas
    guardados — quem passou no HOLDOUT primeiro, depois os da ROBUSTEZ —
    para provar a maquina inteira (export -> compilacao -> testador ->
    relatorio -> portao) sem esperar um finalista completo do funil.
    Os vereditos vao para mt5_diagnostico.jsonl com diagnostico=true:
    NAO sao aprovacao, NAO entram em mt5_verdicts.jsonl e NAO contam em
    numero nenhum do painel/funil. Um juiz por vez, como o oficial."""
    fd = _try_acquire_judge_lock()
    if fd is None:
        log("outro juiz MT5 ja esta julgando — diagnostico pulado (um juiz por vez).")
        return []
    try:
        return _julgar_diagnostico_locked(limite)
    finally:
        _release_judge_lock(fd)


def _julgar_diagnostico_locked(limite):
    try:
        prepare_environment()
        try:
            sec = get_credentials()
        except CredenciaisAusentes as e:
            _set_status("erro")
            print(str(e)); return []
        warmup_login(sec)
        shas, specs = _diag_done()
        cands = [c for c in _diag_candidates() if c["sha"] not in shas and c["spec_hash"] not in specs]
        if not cands:
            log("diagnostico: nenhum quase-finalista novo (holdout/robustez ja diagnosticados ou nenhum guardado).")
            _set_status("aguardando")
            return []
        resultados = []
        for c in cands[:max(1, int(limite))]:
            log("diagnostico (" + c["etapa"] + "): julgando " + os.path.basename(c["zip"]) + " ...")
            cand = stage_zip(c["zip"])
            if c["spec_hash"]: cand["spec_hash"] = c["spec_hash"]
            resultados.append(judge_candidate(cand, sec, diagnostico=c["etapa"]))
        save_prefix()
        _set_status("aguardando")
        return resultados
    except Exception:
        _set_status("erro")
        raise


def show_verdicts():
    """imprime a tabela de vereditos do MT5 ja gravados"""
    if not os.path.exists(VERDICTS_LOG):
        print("nenhum veredito do MT5 ainda — rode a celula do juiz."); return []
    recs = [json.loads(l) for l in open(VERDICTS_LOG, encoding="utf-8") if l.strip()]
    for r in recs:
        m = r.get("metricas") or {}
        print(f"{r.get('ts')}  {r.get('robo'):>10}  {r.get('veredito'):<13}  lucro={m.get('lucro')}  PF={m.get('pf')}  DD={m.get('dd_pct')}%  trades={m.get('trades')}  relatorio={r.get('relatorio') or r.get('erro', '')}")
    return recs


# aliases no estilo das celulas do notebook
preparar = prepare_environment
julgar_aprovados = judge_approved
mostrar_vereditos = show_verdicts
diagnostico = julgar_diagnostico

if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "vereditos"
    if cmd == "preparar": prepare_environment()
    elif cmd == "julgar": judge_approved()
    elif cmd == "diagnostico": julgar_diagnostico(int(sys.argv[2]) if len(sys.argv) > 2 else 3)
    elif cmd == "vereditos": show_verdicts()
    else: print("uso: python mt5_judge.py preparar|julgar|diagnostico [n]|vereditos")
