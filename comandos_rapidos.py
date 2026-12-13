import urllib.request
import urllib.parse
import difflib
import os
import re
import shutil
import socket
import subprocess
import time
import unicodedata
from datetime import datetime


SITES_PADRAO = {
    "whatsapp": ("https://web.whatsapp.com", "WhatsApp Web"),
    "youtube": ("https://www.youtube.com", "YouTube"),
    "gmail": ("https://mail.google.com", "Gmail"),
}

APPS_PADRAO = {
    "spotify": (["spotify"], "https://open.spotify.com", "Spotify"),
    "discord": (["discord"], "https://discord.com/app", "Discord"),
    "vscode": (["code"], None, "VS Code"),
    "navegador": (["google-chrome", "chromium", "chromium-browser", "firefox"], None, "Navegador"),
    "terminal": (["gnome-terminal", "konsole", "xfce4-terminal", "xterm"], None, "Terminal"),
    "calculadora": (["gnome-calculator", "kcalc", "galculator"], None, "Calculadora"),
}


def _normalizar_texto(texto: str) -> str:
    s = texto.strip().lower()
    s = unicodedata.normalize("NFD", s)
    s = "".join(ch for ch in s if unicodedata.category(ch) != "Mn")
    s = re.sub(r"[^a-z0-9\s]", " ", s)
    s = re.sub(r"(.)\1{1,}", r"\1", s)
    s = re.sub(r"\s+", " ", s).strip()

    substituicoes = {
        "whatzap": "whatsapp",
        "watssap": "whatsapp",
        "watsap": "whatsapp",
        "zap": "whatsapp",
        "spotvy": "spotify",
        "espotifai": "spotify",
        "spotifai": "spotify",
        "yt": "youtube",
        "utube": "youtube",
        "disc": "discord",
        "vs": "vscode",
        "vs code": "vscode",
        "q": "que",
        "hrs": "horas",
        "hr": "hora",
        "vc": "voce",
        "tb": "tambem",
        "tbm": "tambem",
        "pq": "porque",
        "msg": "mensagem",
        "som": "volume",
        "abaixa": "abaixar",
        "baixa": "baixar",
        "aumenta": "aumentar",
        "sob": "subir",
        "abre": "abrir",
        "desliga": "desligar",
        "reinicia": "reiniciar",
        "musica": "musica",
        "prox": "proxima",
        "proximo": "proxima",
        "rotina": "rotina",
        "inicio": "inicial",
    }

    return " ".join(substituicoes.get(tok, tok) for tok in s.split()).strip()


def _ler_meminfo_mb() -> tuple[int, int]:
    total_kb = 0
    disponivel_kb = 0
    try:
        with open("/proc/meminfo", "r", encoding="utf-8") as f:
            for linha in f:
                if linha.startswith("MemTotal:"):
                    total_kb = int(linha.split()[1])
                elif linha.startswith("MemAvailable:"):
                    disponivel_kb = int(linha.split()[1])
    except Exception:
        pass
    return total_kb // 1024, disponivel_kb // 1024


def _ler_carga_cpu() -> str:
    try:
        load1, _, _ = os.getloadavg()
        nucleos = os.cpu_count() or 1
        perc = min(100, int((load1 / nucleos) * 100))
        return f"{perc}% (carga {load1:.2f})"
    except Exception:
        return "indisponivel"


def _ler_disco_raiz() -> str:
    try:
        st = os.statvfs("/")
        livre_gb = (st.f_bavail * st.f_frsize) / (1024 ** 3)
        total_gb = (st.f_blocks * st.f_frsize) / (1024 ** 3)
        usado_gb = max(0.0, total_gb - livre_gb)
        return f"Disco principal: {usado_gb:.1f} GB usados de {total_gb:.1f} GB ({livre_gb:.1f} GB livres)."
    except Exception:
        return "Nao consegui ler o espaco em disco."


def _ler_ip_local() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(1.0)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return f"IP local: {ip}."
    except Exception:
        return "Nao consegui identificar o IP local."


def _abrir_url(url: str, rotulo: str) -> str:
    abridor = shutil.which("xdg-open")
    if abridor:
        try:
            subprocess.Popen(
                [abridor, url],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True
            )
            return f"Abrindo {rotulo}."
        except Exception:
            pass
    return f"Nao consegui abrir {rotulo}."


def _abrir_app_ou_url(chave: str) -> str:
    if chave in SITES_PADRAO:
        url, rotulo = SITES_PADRAO[chave]
        return _abrir_url(url, rotulo)

    if chave in APPS_PADRAO:
        binarios, url_fallback, rotulo = APPS_PADRAO[chave]
        for bin_nome in binarios:
            caminho = shutil.which(bin_nome)
            if caminho:
                try:
                    subprocess.Popen(
                        [caminho],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        start_new_session=True
                    )
                    return f"Abrindo {rotulo}."
                except Exception:
                    continue
        if url_fallback:
            return _abrir_url(url_fallback, f"{rotulo} Web")
        return f"Nao encontrei {rotulo} instalado."

    return f"Atalho {chave} nao configurado."


def _executar_rotina_abertura() -> str:
    import shutil, subprocess
    etapas = []

    etapas.append(_abrir_url("https://web.whatsapp.com", "WhatsApp Web"))
    time.sleep(0.15)

    if shutil.which("spotify"):
        try:
            subprocess.Popen(["spotify"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            etapas.append("Spotify")
        except Exception:
            etapas.append(_abrir_url("https://open.spotify.com", "Spotify Web"))
    else:
        etapas.append(_abrir_url("https://open.spotify.com", "Spotify Web"))
    time.sleep(0.15)

    etapas.append(_abrir_url("https://drive.google.com", "Google Drive"))
    time.sleep(0.15)

    etapas.append(_abrir_url("https://calendar.google.com", "Google Agenda"))
    time.sleep(0.15)

    etapas.append(_abrir_url("https://www.youtube.com", "YouTube"))
    time.sleep(0.15)
    etapas.append(_abrir_url("https://gemini.google.com", "Gemini"))

    if not etapas:
        return "Nenhuma etapa da rotina de abertura foi executada."
        try:
            import shutil, subprocess
            opera_bin = shutil.which("opera") or shutil.which("opera-stable")
            if opera_bin:
                subprocess.Popen(
                    [opera_bin],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
        except Exception:
            pass
    return "Rotina iniciada: " + ", ".join(etapas) + "."

def _controlar_midia(acao: str) -> str:
    playerctl = shutil.which("playerctl")
    if playerctl:
        mapa = {
            "play_pause": ["play-pause", "Alternando reproducao."],
            "next": ["next", "Proxima faixa."],
            "previous": ["previous", "Faixa anterior."]
        }
        cmd, msg = mapa[acao]
        try:
            res = subprocess.run([playerctl, cmd], capture_output=True, text=True, timeout=4)
            if res.returncode == 0:
                return msg
        except Exception:
            pass

    dbus_send = shutil.which("dbus-send")
    if dbus_send:
        metodo_map = {
            "play_pause": "PlayPause",
            "next": "Next",
            "previous": "Previous"
        }
        try:
            res = subprocess.run(
                [
                    dbus_send, "--print-reply", "--dest=org.mpris.MediaPlayer2.spotify",
                    "/org/mpris/MediaPlayer2",
                    f"org.mpris.MediaPlayer2.Player.{metodo_map[acao]}"
                ],
                capture_output=True, text=True, timeout=4
            )
            if res.returncode == 0:
                return "Comando de midia enviado ao Spotify."
        except Exception:
            pass

    return "Nenhum reprodutor de midia ativo encontrado."


def _ajustar_volume(acao: str) -> str:
    pactl = shutil.which("pactl")
    amixer = shutil.which("amixer")

    try:
        if pactl:
            if acao == "subir":
                subprocess.run([pactl, "set-sink-volume", "@DEFAULT_SINK@", "+10%"], check=False)
                return "Volume aumentado em 10%."
            if acao == "descer":
                subprocess.run([pactl, "set-sink-volume", "@DEFAULT_SINK@", "-10%"], check=False)
                return "Volume reduzido em 10%."
            if acao == "mutar":
                subprocess.run([pactl, "set-sink-mute", "@DEFAULT_SINK@", "1"], check=False)
                return "Audio mutado."
            if acao == "desmutar":
                subprocess.run([pactl, "set-sink-mute", "@DEFAULT_SINK@", "0"], check=False)
                return "Audio ativado."

        if amixer:
            if acao == "subir":
                subprocess.run([amixer, "-q", "sset", "Master", "10%+"], check=False)
                return "Volume aumentado em 10%."
            if acao == "descer":
                subprocess.run([amixer, "-q", "sset", "Master", "10%-"], check=False)
                return "Volume reduzido em 10%."
            if acao == "mutar":
                subprocess.run([amixer, "-q", "sset", "Master", "mute"], check=False)
                return "Audio mutado."
            if acao == "desmutar":
                subprocess.run([amixer, "-q", "sset", "Master", "unmute"], check=False)
                return "Audio ativado."
    except Exception:
        pass

    return "Nao consegui controlar o volume neste sistema."


def _bloquear_tela() -> str:
    loginctl = shutil.which("loginctl")
    xdg_ss = shutil.which("xdg-screensaver")
    try:
        if loginctl:
            subprocess.run([loginctl, "lock-session"], check=False)
            return "Bloqueando a tela."
        if xdg_ss:
            subprocess.run([xdg_ss, "lock"], check=False)
            return "Bloqueando a tela."
    except Exception:
        pass
    return "Nao consegui bloquear a tela automaticamente."


def _acao_energia(modo: str) -> str:
    systemctl = shutil.which("systemctl")
    if not systemctl:
        return "Comando systemctl nao encontrado."
    try:
        if modo == "desligar":
            subprocess.Popen([systemctl, "poweroff"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return "Desligando o sistema."
        if modo == "reiniciar":
            subprocess.Popen([systemctl, "reboot"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return "Reiniciando o sistema."
    except Exception:
        pass
    return "Nao consegui executar o comando de energia."


def _abrir_pasta(caminho: str, nome_amigavel: str) -> str:
    os.makedirs(caminho, exist_ok=True)
    abridor = shutil.which("xdg-open") or shutil.which("nautilus")
    if abridor:
        try:
            subprocess.Popen(
                [abridor, caminho],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True
            )
            return f"Abrindo pasta {nome_amigavel}."
        except Exception:
            pass
    return f"Nao consegui abrir a pasta {nome_amigavel}."


def _corresponder_aproximado(texto_norm: str, frases_canonicas: list[str], corte: float = 0.72) -> bool:
    if texto_norm in frases_canonicas:
        return True
    if difflib.get_close_matches(texto_norm, frases_canonicas, n=1, cutoff=corte):
        return True
    palavras = texto_norm.split()
    for frase in frases_canonicas:
        f_palavras = frase.split()
        if len(palavras) == len(f_palavras) and len(palavras) > 0:
            similaridades = [
                bool(difflib.get_close_matches(p, [fp], n=1, cutoff=0.72))
                for p, fp in zip(palavras, f_palavras)
            ]
            if all(similaridades):
                return True
    return False



def _processar_comandos_extras(texto: str):
    t = _normalizar_texto(texto)
    if not t:
        return None

    for prefixo in ("pesquisar ", "pesquisa ", "buscar ", "busca ", "procurar ", "procura "):
        if t.startswith(prefixo):
            termo = texto.strip()[len(prefixo):].strip()
            if termo:
                url = "https://www.google.com/search?q=" + urllib.parse.quote_plus(termo)
                return _abrir_url(url, f"Pesquisa por '{termo}'")

    if any(k in t for k in ("diagnostico ultron", "diagnóstico ultron", "status ultron", "saude do sistema")):
        home = os.path.expanduser("~")
        venv_ok = os.path.exists(os.path.join(home, "ULTRON", ".venv"))
        holo_ok = os.path.exists(os.path.join(home, "ULTRON", "visual", "holograma.html"))
        return (
            f"Diagnóstico ULTRON: venv={'OK' if venv_ok else 'AUSENTE'}, "
            f"holograma={'OK' if holo_ok else 'AUSENTE'}, diretório={os.path.join(home, 'ULTRON')}."
        )

    return None


_PENDENTE_CRITICO = {"acao": None}

def _verificar_ollama_rapido() -> str:
    try:
        req = urllib.request.urlopen("http://127.0.0.1:11434/api/tags", timeout=1.5)
        if req.status == 200:
            return "Ollama: online"
    except Exception:
        pass
    return "Ollama: offline/sem resposta"

def _verificar_vosk_rapido(base_dir: str) -> str:
    for nome in ("model", "models", "vosk-model", "vosk"):
        if os.path.exists(os.path.join(base_dir, nome)):
            return f"Vosk: pasta '{nome}' encontrada"
    for raiz, dirs, _ in os.walk(base_dir):
        if raiz.count(os.sep) - base_dir.count(os.sep) > 2:
            dirs[:] = []
            continue
        for d in dirs:
            if "vosk" in d.lower():
                return f"Vosk: '{d}' encontrado"
    return "Vosk: modelo local não detectado"

def _verificar_audio_rapido() -> str:
    ferramentas = [cmd for cmd in ("pactl", "wpctl", "aplay", "paplay") if shutil.which(cmd)]
    if ferramentas:
        return f"Áudio: OK ({', '.join(ferramentas[:3])})"
    return "Áudio: utilitários CLI não encontrados"

def _executar_diagnostico_completo() -> str:
    base_dir = "/home/perin/ULTRON"
    venv_ok = os.path.exists(os.path.join(base_dir, ".venv"))
    holo_ok = os.path.exists(os.path.join(base_dir, "visual", "holograma.html"))
    partes = [
        f"Pasta: {'OK' if os.path.exists(base_dir) else 'AUSENTE'}",
        f".venv: {'OK' if venv_ok else 'AUSENTE'}",
        f"Holograma: {'OK' if holo_ok else 'AUSENTE'}",
        _verificar_ollama_rapido(),
        _verificar_vosk_rapido(base_dir),
        _verificar_audio_rapido(),
    ]
    return " | ".join(partes)

def _ativar_modo_foco() -> str:
    acoes = []
    if shutil.which("pactl"):
        res = subprocess.run(["pactl", "set-sink-mute", "@DEFAULT_SINK@", "1"], capture_output=True, text=True)
        if res.returncode == 0:
            acoes.append("áudio principal mutado via pactl")
    elif shutil.which("wpctl"):
        res = subprocess.run(["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "1"], capture_output=True, text=True)
        if res.returncode == 0:
            acoes.append("áudio principal mutado via wpctl")
    if not acoes:
        return "Modo foco ativado (nenhum controlador de áudio compatível detectado automaticamente)."
    return f"Modo foco ativado: {', '.join(acoes)}."

def _processar_comandos_avancados(texto: str):
    t = _normalizar_texto(texto)
    if not t:
        return None

    # Confirmação de ação crítica pendente
    if t in ("confirmar desligar", "confirmar desligamento"):
        if _PENDENTE_CRITICO["acao"] == "desligar":
            _PENDENTE_CRITICO["acao"] = None
            subprocess.Popen(["systemctl", "poweroff"])
            return "Confirmação recebida. Iniciando desligamento do sistema."
        return "Não há desligamento pendente de confirmação."

    if t in ("confirmar reiniciar", "confirmar reinicializacao"):
        if _PENDENTE_CRITICO["acao"] == "reiniciar":
            _PENDENTE_CRITICO["acao"] = None
            subprocess.Popen(["systemctl", "reboot"])
            return "Confirmação recebida. Reiniciando o sistema."
        return "Não há reinicialização pendente de confirmação."

    if t in ("cancelar acao", "cancelar comando", "abortar"):
        if _PENDENTE_CRITICO["acao"]:
            anterior = _PENDENTE_CRITICO["acao"]
            _PENDENTE_CRITICO["acao"] = None
            return f"Ação crítica '{anterior}' cancelada."
        return "Nenhuma ação crítica pendente."

    # Intercepta pedidos de desligar/reiniciar para exigir confirmação explícita
    if any(p in t for p in ("desligar pc", "desligar computador", "desligar o pc", "poweroff")):
        _PENDENTE_CRITICO["acao"] = "desligar"
        return "Atenção: desligar o PC é uma ação crítica. Diga ou digite 'confirmar desligar' para prosseguir."

    if any(p in t for p in ("reiniciar pc", "reiniciar computador", "reiniciar o pc", "reboot")):
        _PENDENTE_CRITICO["acao"] = "reiniciar"
        return "Atenção: reiniciar o PC é uma ação crítica. Diga ou digite 'confirmar reiniciar' para prosseguir."

    # Diagnóstico do sistema ULTRON
    if any(k in t for k in (
        "verificar sistema ultron",
        "verificar o sistema ultron",
        "diagnostico ultron",
        "diagnóstico ultron",
        "checar sistema",
        "status ultron",
    )):
        return _executar_diagnostico_completo()

    # Modo foco
    if any(k in t for k in ("modo foco", "ativar foco", "entrar em modo foco")):
        return _ativar_modo_foco()

    # Tocar música/playlist
    for prefixo in ("tocar ", "toca ", "coloca ", "colocar "):
        if t.startswith(prefixo):
            consulta = texto.strip()[len(prefixo):].strip()
            if consulta and consulta not in ("musica", "música", "som"):
                url = "https://open.spotify.com/search/" + urllib.parse.quote(consulta)
                return _abrir_url(url, f"Spotify: '{consulta}'")

    # Pesquisa rápida no navegador
    for prefixo in ("pesquisar ", "pesquisa ", "buscar ", "busca ", "procurar ", "procura "):
        if t.startswith(prefixo):
            termo = texto.strip()[len(prefixo):].strip()
            if termo:
                url = "https://www.google.com/search?q=" + urllib.parse.quote_plus(termo)
                return _abrir_url(url, f"Pesquisa: '{termo}'")

    return None

def processar_comando_rapido(texto: str) -> str | None:
    avancado = _processar_comandos_avancados(texto)
    if avancado:
        return avancado

    t = _normalizar_texto(texto)
    if not t:
        return None

    # 0. Rotina de abertura
    if any(p in t for p in ["rotina inicial", "rotina de abertura", "rotina de trabalho", "iniciar rotina"]) or _corresponder_aproximado(
        t, ["rotina inicial", "rotina abertura", "rotina trabalho", "iniciar rotina"]
    ):
        return _executar_rotina_abertura()

    # 1. Hora e data
    if any(p in t for p in ["que horas", "hora atual", "qual a hora", "me fala a hora"]) or _corresponder_aproximado(
        t, ["que horas sao", "qual hora", "horas"]
    ):
        agora = datetime.now().strftime("%H:%M")
        return f"Agora sao {agora}."

    if any(p in t for p in ["que dia e hoje", "data de hoje", "qual a data"]) or _corresponder_aproximado(
        t, ["que dia hoje", "data hoje"]
    ):
        hoje = datetime.now().strftime("%d/%m/%Y")
        return f"Hoje e {hoje}."

    # 2. Status do sistema, disco e rede
    if any(p in t for p in ["status do sistema", "uso de ram", "uso de cpu", "como esta o pc", "como ta o pc"]) or _corresponder_aproximado(
        t, ["status sistema", "uso ram", "uso cpu", "como esta pc"]
    ):
        cpu_str = _ler_carga_cpu()
        total_mb, disp_mb = _ler_meminfo_mb()
        if total_mb > 0:
            usada_mb = total_mb - disp_mb
            return f"CPU em {cpu_str}. RAM usada: {usada_mb} MB de {total_mb} MB."
        return f"CPU em {cpu_str}."

    if any(p in t for p in ["espaco em disco", "quanto tem de disco", "armazenamento", "espaco livre"]) or _corresponder_aproximado(
        t, ["espaco disco", "disco livre"]
    ):
        return _ler_disco_raiz()

    if any(p in t for p in ["qual meu ip", "qual o meu ip", "ip local", "meu ip"]) or _corresponder_aproximado(
        t, ["meu ip", "ip local"]
    ):
        return _ler_ip_local()

    # 3. Sites e apps (WhatsApp, Spotify, YouTube, Discord, VS Code, Gmail, etc.)
    for nome_alvo in ["whatsapp", "spotify", "youtube", "discord", "vscode", "gmail"]:
        if (
            f"abrir {nome_alvo}" in t
            or f"abre {nome_alvo}" in t
            or t == nome_alvo
            or _corresponder_aproximado(t, [f"abrir {nome_alvo}", f"abre {nome_alvo}", nome_alvo])
        ):
            return _abrir_app_ou_url(nome_alvo)

    # 4. Controle de midia
    if any(p in t for p in ["pausar musica", "tocar musica", "pausar", "continuar musica"]) or _corresponder_aproximado(
        t, ["pausar musica", "tocar musica", "pausar", "play pause"]
    ):
        return _controlar_midia("play_pause")

    if any(p in t for p in ["proxima musica", "pular musica", "proxima faixa"]) or _corresponder_aproximado(
        t, ["proxima musica", "pular musica", "proxima faixa"]
    ):
        return _controlar_midia("next")

    if any(p in t for p in ["musica anterior", "voltar musica", "faixa anterior"]) or _corresponder_aproximado(
        t, ["musica anterior", "voltar musica", "faixa anterior"]
    ):
        return _controlar_midia("previous")

    # 5. Pastas rapidas
    home = os.path.expanduser("~")
    if any(p in t for p in ["abrir downloads", "pasta downloads"]) or _corresponder_aproximado(t, ["abrir downloads", "downloads"]):
        return _abrir_pasta(os.path.join(home, "Downloads"), "Downloads")
    if any(p in t for p in ["abrir documentos", "pasta documentos"]) or _corresponder_aproximado(t, ["abrir documentos", "documentos"]):
        return _abrir_pasta(os.path.join(home, "Documents"), "Documentos")

    # 6. Volume, tela e energia
    if any(p in t for p in ["aumentar volume", "subir volume", "mais alto"]) or _corresponder_aproximado(t, ["aumentar volume", "subir volume"]):
        return _ajustar_volume("subir")
    if any(p in t for p in ["abaixar volume", "diminuir volume", "baixar volume", "mais baixo"]) or _corresponder_aproximado(t, ["abaixar volume", "baixar volume", "diminuir volume"]):
        return _ajustar_volume("descer")
    if any(p in t for p in ["mutar", "mudo", "silenciar"]) or _corresponder_aproximado(t, ["mutar", "mudo", "silenciar"]):
        return _ajustar_volume("mutar")
    if any(p in t for p in ["desmutar", "tirar o mudo", "ativar som", "voltar o som"]) or _corresponder_aproximado(t, ["desmutar", "ativar som"]):
        return _ajustar_volume("desmutar")
    if any(p in t for p in ["bloquear tela", "trancar tela", "bloquear o pc", "trancar o pc"]) or _corresponder_aproximado(t, ["bloquear tela", "trancar tela"]):
        return _bloquear_tela()
    if any(p in t for p in ["desligar pc", "desligar o pc", "desligar sistema", "desligar computador"]) or _corresponder_aproximado(t, ["desligar pc", "desligar sistema"]):
        return _acao_energia("desligar")
    if any(p in t for p in ["reiniciar pc", "reiniciar o pc", "reiniciar sistema", "reiniciar computador"]) or _corresponder_aproximado(t, ["reiniciar pc", "reiniciar sistema"]):
        return _acao_energia("reiniciar")

    # 7. Utilitarios do sistema
    for util_nome in ["navegador", "terminal", "calculadora"]:
        if t.startswith(f"abrir {util_nome}") or t == util_nome or _corresponder_aproximado(t, [f"abrir {util_nome}", util_nome]):
            return _abrir_app_ou_url(util_nome)

    return None
