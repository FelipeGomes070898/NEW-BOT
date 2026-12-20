# Liga a fabrica (celula 3 do notebook executa este arquivo)
import subprocess, time, requests, os, secrets
# se a célula 1 (configuração) não foi rodada nesta sessão do Colab, usa valores padrão em vez de dar NameError
NUCLEOS = globals().get('NUCLEOS', 12)
META_DIARIA_USD = globals().get('META_DIARIA_USD', 30)
BANCA_USD = globals().get('BANCA_USD', 1000)
nuc = max(1, min(int(NUCLEOS), (os.cpu_count() or 1) - (1 if (os.cpu_count() or 1) > 2 else 0)))      # deixa 1 nucleo livre p/ o painel/tunel responderem rapido
SENHA = secrets.token_urlsafe(16)      # senha do painel: só quem tem o link completo entra
subprocess.run(['pkill', '-f', 'server.py 8765'], capture_output=True); time.sleep(2)      # derruba servidor de uma execucao anterior (senão ele segura a porta com a senha antiga e o painel dá 'acesso negado')
env = dict(os.environ, FAB_MT5=FAC + '/mt5_out/MQL5', FAB_TOKEN=SENHA, FAB_HOST='::', FAB_STATE=EST + '/memoria', FAB_SESSION=SESSAO)
H = {'Cookie': 'fab=' + SENHA}
proc = None
def ligar():
    """liga o servidor em uma sessão própria: interromper uma célula (Ctrl+C / parar) não derruba mais a fábrica"""
    global proc
    subprocess.run(['pkill', '-f', 'server.py 8765'], capture_output=True); time.sleep(2)
    log = open(FAC + '/server.log', 'a')
    proc = subprocess.Popen(['python', '-W', 'ignore', 'server.py', '8765', '--cores', str(nuc)], cwd=FAC, stdout=log, stderr=subprocess.STDOUT, env=env, start_new_session=True)
    for _ in range(180):
        if proc.poll() is not None: print('  o servidor caiu ao ligar. Fim do log:\n' + open(FAC + '/server.log').read()[-1500:]); return False
        try: requests.get('http://127.0.0.1:8765/api/state?since=0', headers=H, timeout=2); break
        except Exception: time.sleep(2)
    else: print('  o servidor não respondeu em 6 minutos'); return False
    requests.get(f'http://127.0.0.1:8765/api/set?pace=0&min_daily=2&meta_final={META_DIARIA_USD}&bank={BANCA_USD}', headers=H)
    return True
if ligar(): print(f'fábrica ligada com {nuc} núcleo(s). Rode a próxima célula para abrir o painel fora do Colab.')
if (os.cpu_count() or 1) <= 2: print(f'\n⚠ ATENÇÃO: este Colab tem só {os.cpu_count()} núcleos (máquina T4/grátis), por isso NUCLEOS não passa disso. Para usar 12: menu Ambiente de execução → Alterar tipo de ambiente de execução → escolha a máquina com mais CPU (L4) → Salvar → rode as células de novo.')

# baixa mais dados de mercado e ferramentas em segundo plano (nao trava a fabrica; log em /content/baixar_auto.log)
try:
    subprocess.Popen(['python', '-W', 'ignore', FAC + '/baixar_auto.py'], cwd=FAC, stdout=open('/content/baixar_auto.log', 'a'), stderr=subprocess.STDOUT, start_new_session=True)
    print('baixando em segundo plano: mais pares (EURUSD, GBPUSD, USDJPY, AUDUSD, GBPJPY, EURJPY, NZDUSD, USDCAD, BTCUSD) e ferramentas extras. Acompanhe: /content/baixar_auto.log')
except Exception as e: print('downloads extras não iniciaram:', repr(e)[:100])
