# Instala o MetaTrader 5 no Colab (Linux) com Wine 11.6 (build Kron4ek amd64-wow64)
# + instalador oficial da MetaQuotes (mt5setup.exe).
# Por que: o Wine 9/10 do apt dispara o anti-depurador do MT5 (NtRaiseHardError 0x50000018).
# Um relato publico (mql5.com/en/blogs/post/782401) funcionou com o Wine 11.6 wow64.
# Nao digita senha: o login da conta demo e feito pelo usuario.
import hashlib, os, subprocess, time

WINE_URL = "https://github.com/Kron4ek/Wine-Builds/releases/download/11.6/wine-11.6-amd64-wow64.tar.xz"
WINE_SHA = "045549657b513c2fb191734b0434c81000b36ba4d482d1688bf99f80a8ee07a5"
MT5_URL = "https://download.mql5.com/cdn/web/metaquotes.software.corp/mt5/mt5setup.exe"
DIR = "/content/mt5new"
TAR = DIR + "/wine.tar.xz"
WINE = DIR + "/wine/bin/wine"
PFX = DIR + "/prefix"
EXE = DIR + "/mt5setup.exe"


def sh(cmd, env=None, timeout=900):
    e = dict(os.environ)
    if env:
        e.update(env)
    try:
        r = subprocess.run(cmd, shell=True, capture_output=True, text=True, env=e, timeout=timeout)
        print(f"$ {cmd}\n{(r.stdout + r.stderr)[-800:]}", flush=True)
        return r.returncode
    except subprocess.TimeoutExpired:
        print(f"$ {cmd}\nTEMPO ESGOTADO ({timeout}s)", flush=True)
        return -9


os.makedirs(DIR, exist_ok=True)
print("1/5 instalando xvfb...", flush=True)
sh("apt-get install -y -qq xvfb")

print("2/5 baixando Wine 11.6 (~86 MB) e conferindo SHA256...", flush=True)
if not os.path.exists(TAR):
    sh(f"wget -q -O {TAR} '{WINE_URL}'")
h = hashlib.sha256(open(TAR, "rb").read()).hexdigest() if os.path.exists(TAR) else ""
print("sha256 ok" if h == WINE_SHA else f"SHA256 DIFERENTE: {h} - parando", flush=True)
if h != WINE_SHA:
    raise SystemExit(1)
if not os.path.exists(WINE):
    os.makedirs(DIR + "/wine", exist_ok=True)
    sh(f"tar -xf {TAR} -C {DIR}/wine --strip-components=1")

print("3/5 baixando mt5setup.exe oficial da MetaQuotes...", flush=True)
if not (os.path.exists(EXE) and os.path.getsize(EXE) > 500_000):
    sh(f"wget -q -O {EXE} '{MT5_URL}'")
print("tamanho mt5setup:", os.path.getsize(EXE) if os.path.exists(EXE) else 0, flush=True)

env = {"WINEPREFIX": PFX, "DISPLAY": ":99", "WINEDEBUG": "-all", "WINEDLLOVERRIDES": "mscoree,mshtml=d"}
subprocess.Popen("Xvfb :99 -screen 0 1280x800x24 >/dev/null 2>&1", shell=True, start_new_session=True)
time.sleep(2)
print("4/5 criando prefixo novo e rodando o instalador...", flush=True)
sh(f"timeout 300 {WINE} wineboot --init", env=env, timeout=320)
sh(f"timeout 600 {WINE} {EXE} /auto", env=env, timeout=620)

print("5/5 procurando terminal64.exe...", flush=True)
sh(f"find {PFX} -iname terminal64.exe | head -3")
print("fim. Login da conta demo: o usuario faz (nao automatizo senha).", flush=True)
