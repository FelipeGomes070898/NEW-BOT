# Celula 4: link do painel pelo proprio Colab (servidor do Colab), como era antes. Sem tunel e sem painel embutido.
import requests
from google.colab import output
def mostrar_links():
    print('=== LINK DO PAINEL DA FÁBRICA ===')
    try:
        r = requests.get(f'http://127.0.0.1:8765/api/state?since=0&k={SENHA}', timeout=5)
        print('servidor da fábrica:', 'OK' if r.status_code == 200 else 'HTTP %s' % r.status_code)
    except Exception as e:
        print('servidor da fábrica: NÃO respondeu (' + type(e).__name__ + '): rode a célula 3 de novo')
    try: proxy = output.eval_js('google.colab.kernel.proxyPort(8765)')
    except Exception: proxy = None
    if proxy: print('>>> ABRA ESTE LINK (servidor do Colab, só você logado no Google):\n' + proxy.rstrip('/') + '/?k=' + SENHA)
    else: print('Não consegui gerar o link do Colab agora. Rode esta célula de novo.')
    print('\nQuem tiver o link completo controla a fábrica. O link muda a cada sessão.')
mostrar_links()
