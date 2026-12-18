# Painel externo do Colab: abre um tunel publico e SO mostra o link depois de confirmar que ele responde.
# Este arquivo e executado pela celula 4 do notebook (exec), no mesmo espaco de nomes: usa SENHA e ROOT.
import subprocess, re, os, time, urllib.request, requests, shutil, socket
CF = '/content/cloudflared'
tun = globals().get('tun'); URL = None; N = globals().get('N', 0)

def _fechar():
    global tun
    try: tun.terminate(); tun.wait(5)
    except Exception: pass

def _ok(u, tries=4, espera=3):
    """True se o link publico responde (200 do painel ou 401 = precisa da chave). Devolve (ok, detalhe)"""
    det = ''
    for _ in range(tries):
        try:
            r = requests.get(u + '/api/state', timeout=10); det = 'HTTP %s' % r.status_code
            if r.status_code in (200, 401): return True, det
        except Exception as e: det = type(e).__name__
        time.sleep(espera)
    return False, det

def abrir_tunel():
    """Tenta, em ordem: localhost.run (ssh), cloudflared http2, cloudflared quic. Fica com o primeiro cujo link realmente responde."""
    global tun, URL, N
    _fechar(); URL = None
    subprocess.run(['pkill', '-f', 'nokey@localhost.run'], capture_output=True)
    if not os.path.exists(CF) and True:
        try: urllib.request.urlretrieve('https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64', CF); os.chmod(CF, 0o755)
        except Exception as e: print('  (cloudflared indisponivel:', e, ')')
    tent = ([('ssh', '')] if shutil.which('ssh') else []) + ([('cf', 'http2'), ('cf', 'quic')] if os.path.exists(CF) else [])
    for kind, proto in tent:
        N += 1; log = f'/content/tunel{N}.log'
        if kind == 'cf':
            cmd = [CF, 'tunnel', '--no-autoupdate', '--protocol', proto, '--url', 'http://127.0.0.1:8765']; rx = r'https://(?!api\.)[a-z0-9-]+\.trycloudflare\.com'; pronto = 'Registered tunnel connection'; nome = 'Cloudflare ' + proto
        else:
            cmd = ['ssh', '-o', 'StrictHostKeyChecking=no', '-o', 'UserKnownHostsFile=/dev/null', '-o', 'ServerAliveInterval=30', '-R', '80:127.0.0.1:8765', 'nokey@localhost.run']; rx = r'https://[a-z0-9]+(?:\.app)?\.lhr\.life'; pronto = ''; nome = 'localhost.run'
        tun = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=open(log, 'w'), stderr=subprocess.STDOUT)
        t0 = time.time(); cand = None
        while time.time() - t0 < 50 and not cand:
            txt = open(log, errors='ignore').read(); m = re.search(rx, txt)
            if m and (not pronto or pronto in txt): cand = m.group(0)
            elif tun.poll() is not None: break
            else: time.sleep(2)
        if cand:
            ok, det = _ok(cand)
            print(f'  tunel {nome}:', 'respondeu ✔' if ok else 'nao respondeu (' + det + '), tentando outro…')
            if ok: URL = cand; return URL
        else: print(f'  tunel {nome}: nao abriu, tentando outro…')
        _fechar()
    return URL

def mostrar_links():
    print('=== PAINEL DA FÁBRICA ===')
    try:
        r = requests.get(f'http://127.0.0.1:8765/api/state?since=0&k={SENHA}', timeout=5); print('servidor da fábrica:', 'OK' if r.status_code == 200 else 'HTTP %s' % r.status_code)
    except Exception as e: print('servidor da fábrica: NÃO respondeu (' + type(e).__name__ + '): rode a célula 3 de novo')
    if URL:
        print('\n>>> ABRA ESTE LINK (testado, responde):\n' + URL + '/?k=' + SENHA)
        print('\nQuem tiver o link completo controla a fábrica. O link muda a cada sessão e o túnel cai se esta célula for interrompida.')
    else:
        print('Nenhum túnel público respondeu. Último log:\n' + ''.join(open(f'/content/tunel{N}.log', errors='ignore').readlines()[-8:]))
        print('A fábrica continua rodando; robôs e memória são salvos no Drive. Rode esta célula de novo para tentar outra vez.')
    print('(o endereço direto "...colab.dev" dá erro 404 como link comum: não use)')

def painel_no_colab(altura=820):
    # painel direto dentro do Colab (como antes); o link do tunel acima continua como reserva
    try:
        from google.colab import output
        print('\n>>> PAINEL AQUI NO COLAB (abaixo). Se ficar em branco, use o link do túnel acima.')
        output.serve_kernel_port_as_iframe(8765, path='/?k=' + SENHA, height=str(altura))
    except Exception as e: print('painel dentro do Colab indisponível (' + type(e).__name__ + '): use o link do túnel')

abrir_tunel(); mostrar_links(); painel_no_colab()
