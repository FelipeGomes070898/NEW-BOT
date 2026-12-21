# Instala o MetaTrader 5 da HFM no Colab (Linux) via Wine.
# Fonte oficial: pagina da HFM -> download.terminal.free/cdn/web/12018/mt5/hfmarketsglobal5setup.exe
# Nao digita senha: o login da conta demo e feito pelo usuario.
import os, subprocess, sys

URL = "https://download.terminal.free/cdn/web/12018/mt5/hfmarketsglobal5setup.exe"
DIR = "/content/mt5"
EXE = DIR + "/hfmarketsglobal5setup.exe"
PFX = DIR + "/wineprefix"
LOG = "/content/instalar_mt5.log"


def sh(cmd, env=None, timeout=1800):
    e = dict(os.environ)
    if env:
        e.update(env)
    r = subprocess.run(cmd, shell=True, capture_output=True, text=True, env=e, timeout=timeout)
    out = (r.stdout + r.stderr)[-1500:]
    print(f"$ {cmd}\n{out}", flush=True)
    return r.returncode


os.makedirs(DIR, exist_ok=True)
print("1/4 instalando wine e xvfb (apt)...", flush=True)
sh("dpkg --add-architecture i386; apt-get update -qq")
sh("DEBIAN_FRONTEND=noninteractive apt-get install -y -qq wine wine64 xvfb cabextract")

print("2/4 baixando instalador oficial da HFM...", flush=True)
if not (os.path.exists(EXE) and os.path.getsize(EXE) > 1_000_000):
    sh(f"wget -q -O {EXE} '{URL}'")
print("tamanho:", os.path.getsize(EXE) if os.path.exists(EXE) else 0, "bytes", flush=True)

print("3/4 rodando instalador (silencioso, dentro do wine)...", flush=True)
env = {"WINEPREFIX": PFX, "WINEARCH": "win64", "DISPLAY": ":99", "WINEDEBUG": "-all"}
subprocess.Popen("Xvfb :99 -screen 0 1280x800x24 >/dev/null 2>&1", shell=True, start_new_session=True)
sh("wineboot -i", env=env, timeout=600)
sh(f"wine {EXE} /auto", env=env, timeout=1500)

print("4/4 procurando terminal64.exe...", flush=True)
sh(f"find {PFX} -iname terminal64.exe | head", env=env)
print("pronto. Login da conta demo HFM: o usuario faz (nao automatizo senha).", flush=True)
