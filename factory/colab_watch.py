# Acompanha e salva (celula 5 do notebook executa este arquivo)
import time, shutil, requests, os, glob
DEST = EST + '/robos_aprovados/' + SESSAO          # um nome por sessão: os números dos robôs recomeçam a cada sessão
erro_env = {'v': ''}
def salvar_estado(msg='estado', mostrar=True):
    """copia robôs + memória para o branch dados e envia. Mostra o motivo exato se falhar."""
    os.makedirs(DEST, exist_ok=True)
    if os.path.isdir(FAC + '/aprovados'): shutil.copytree(FAC + '/aprovados', DEST + '/json', dirs_exist_ok=True)
    ex = FAC + '/mt5_out/MQL5/Experts'
    if os.path.isdir(ex):
        os.makedirs(DEST + '/mql5', exist_ok=True)
        for f in glob.glob(ex + '/Fab_*.mq5'): shutil.copy(f, DEST + '/mql5/')
        inc = FAC + '/mt5_out/MQL5/Include/FactoryCore.mqh'
        if os.path.exists(inc): shutil.copy(inc, DEST + '/mql5/')
    if DRIVE:                                                  # cópia no Drive (não depende de token)
        try:
            shutil.copytree(EST + '/memoria', DRIVE + '/memoria', dirs_exist_ok=True); shutil.copytree(DEST, DRIVE + '/robos_aprovados/' + SESSAO, dirs_exist_ok=True)
            if mostrar: print('  salvo no Drive (Meu Drive/Fabrica_de_Robos)')
        except Exception as e: print('  falha ao salvar no Drive:', repr(e)[:120])
    if not TOKEN or erro_env.get('off'): return
    git(EST, 'add', '-A')
    if not git(EST, 'status', '--porcelain').stdout.strip(): return
    git(EST, 'commit', '-q', '-m', f'{msg} {time.strftime("%d/%m %H:%M")}')
    for tent in range(3):
        r = git(EST, 'push', '-q', 'origin', 'HEAD:dados')
        if r.returncode == 0:
            if mostrar: print('  salvo no GitHub (branch dados)')
            erro_env['v'] = ''; return
        err = mask(r.stderr).strip()
        if 'rejected' in err or 'fetch first' in err or 'non-fast-forward' in err:       # alguém (outra sessão) enviou antes: junta e tenta de novo
            git(EST, 'fetch', '-q', 'origin', 'dados'); git(EST, 'rebase', '-q', '--autostash', 'FETCH_HEAD')
        else: break
    if err != erro_env['v']:
        erro_env['v'] = err; print('  FALHA no envio ao GitHub:', err[-400:])
        if '403' in err or 'denied' in err.lower() or 'Permission' in err: erro_env['off'] = True; print('  (GitHub só leitura: não vou insistir. Robôs e memória seguem sendo salvos no Drive.)'); print('  -> o token não tem permissão de escrita. Crie um token (fine-grained) com Contents: Read and write neste repositório e troque o Secret GITHUB_TOKEN.')
        elif '401' in err or 'Authentication' in err or 'could not read' in err.lower(): print('  -> token inválido ou expirado: gere outro e atualize o Secret GITHUB_TOKEN.')
# teste de escrita logo no começo: avisa na hora, sem esperar 10 minutos
salvar_estado('inicio da sessao')
try:
    i = 0; falhas_tunel = 0
    while True:
        if proc.poll() is not None:      # o servidor morreu: religa sozinho (a memória do que já foi testado é recarregada)
            print('  fábrica parou (código', proc.poll(), '); religando...'); salvar_estado('religando', mostrar=False)
            if not ligar(): time.sleep(30); continue
        try: s = requests.get('http://127.0.0.1:8765/api/state?since=0', headers=H, timeout=10).json()
        except Exception as e: print('  painel sem resposta, tentando de novo:', repr(e)[:80]); time.sleep(10); continue
        c = s.get('counts') if isinstance(s, dict) else None
        if not c:                                # resposta sem dados (ex.: "acesso negado" = servidor antigo com outra senha na porta)
            print('  o servidor respondeu sem dados:', str(s)[:90], '-> religando a fábrica...')
            if not ligar(): time.sleep(30)
            continue
        n_ap = len(glob.glob(FAC + '/aprovados/*.json')); m = s.get('mem', {})
        print(time.strftime('%H:%M:%S'), f"gerados {c['gerados']} | treino {c['treino']} | robustos {c['robustos']} | meta {c['meta']} | salvos {n_ap} | memória {m.get('total', 0)} testados, {m.get('repetidos', 0)} repetidos evitados | {s['rate']}/min")
        i += 1
        try:
            vivo = URL and tun is not None and tun.poll() is None and _ok(URL, tries=1, espera=0)[0]      # processo vivo E link respondendo
            falhas_tunel = 0 if vivo or not URL else falhas_tunel + 1
            if URL and falhas_tunel >= 2: print('  túnel caiu; reabrindo...'); abrir_tunel(); mostrar_links(); falhas_tunel = 0
        except Exception as e: print('  erro no túnel:', e)
        time.sleep(60)
        if i % 5 == 0: salvar_estado()
except KeyboardInterrupt:
    salvar_estado('parou'); print('parou de acompanhar (a fábrica continua rodando). Estado salvo.')