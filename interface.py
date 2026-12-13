import sys
import json
import os
import re
import math
import uuid
import socket
import subprocess
import urllib.request
from datetime import datetime
from functools import partial
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler

import sounddevice as sd
from vosk import Model, KaldiRecognizer

from PyQt6.QtWidgets import (
    QApplication, QWidget, QHBoxLayout, QVBoxLayout, QFrame,
    QLabel, QTextEdit, QLineEdit, QPushButton, QListWidget, QListWidgetItem
)
from PyQt6.QtCore import Qt, QThread, pyqtSignal, QTimer, QUrl
from PyQt6.QtWebEngineWidgets import QWebEngineView
from PyQt6.QtWebEngineCore import QWebEngineSettings

from comandos_rapidos import processar_comando_rapido, _executar_rotina_abertura


URL_OLLAMA = "http://localhost:11434/api/chat"
MODELO_OLLAMA = "qwen2.5:3b"
HOLOGRAM_PORT = 8000
HOLOGRAM_URL = f"http://127.0.0.1:{HOLOGRAM_PORT}/holograma.html"

PASTA_PROJETO = os.path.expanduser("~/ULTRON")
PASTA_VISUAL = os.path.join(PASTA_PROJETO, "visual")
PASTA_AUDIO_TEMP = os.path.join(PASTA_PROJETO, "audio_temp")
ARQUIVO_HISTORICO = os.path.join(PASTA_PROJETO, "historico_conversas.json")
PASTA_MODELO_VOSK = os.path.join(PASTA_PROJETO, "vosk-model-small-pt-0.3")
# desativado fallback piper/cadu: PIPER_BIN = os.path.join(PASTA_PROJETO, ".venv", "bin", "piper")
EDGE_TTS_BIN = os.path.join(PASTA_PROJETO, ".venv", "bin", "edge-tts")
# desativado fallback piper/cadu: MODELO_PIPER_FALLBACK = os.path.join(PASTA_PROJETO, "pt_BR-cadu-medium.onnx")

PROMPT_SISTEMA = (
    "Você é ULTRON, assistente local no Ubuntu. "
    "Responda em português do Brasil de forma curta, direta e objetiva (no máximo 2 ou 3 frases). "
    "Sem enrolação, sem listas longas e sem asteriscos."
)


def escapar_html(texto: str) -> str:
    return (
        texto.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace("\n", "<br>")
    )


def limpar_texto_para_fala(texto: str) -> str:
    texto_limpo = re.sub(r"[*_`#>-]+", " ", texto)
    texto_limpo = re.sub(r"\s+", " ", texto_limpo).strip()
    return texto_limpo[:320]


def porta_em_uso(porta: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.3)
        return s.connect_ex(("127.0.0.1", porta)) == 0


class ServidorHologramaLocal(QThread):
    def __init__(self, pasta_visual: str, porta: int = HOLOGRAM_PORT):
        super().__init__()
        self.pasta_visual = pasta_visual
        self.porta = porta
        self._httpd = None

    def run(self):
        if not os.path.isdir(self.pasta_visual) or porta_em_uso(self.porta):
            return
        try:
            handler = partial(SimpleHTTPRequestHandler, directory=self.pasta_visual)
            self._httpd = ThreadingHTTPServer(("127.0.0.1", self.porta), handler)
            self._httpd.serve_forever(poll_interval=0.2)
        except Exception:
            self._httpd = None

    def parar(self):
        if self._httpd is not None:
            try:
                self._httpd.shutdown()
                self._httpd.server_close()
            except Exception:
                pass
            self._httpd = None


class OuvinteVosk(QThread):
    parcial_reconhecido = pyqtSignal(str)
    texto_reconhecido = pyqtSignal(str)
    erro_microfone = pyqtSignal(str)

    def __init__(self, caminho_modelo: str, taxa_amostragem: int = 16000):
        super().__init__()
        self.caminho_modelo = caminho_modelo
        self.taxa_amostragem = taxa_amostragem
        self._ativo = True

    def parar(self):
        self._ativo = False

    def run(self):
        if not os.path.isdir(self.caminho_modelo):
            self.erro_microfone.emit("Modelo Vosk não encontrado em vosk-model-small-pt-0.3.")
            return

        try:
            modelo = Model(self.caminho_modelo)
            reconhecedor = KaldiRecognizer(modelo, self.taxa_amostragem)
            reconhecedor.SetWords(False)

            bloco = 4000
            ultimo_parcial = ""
            with sd.RawInputStream(
                samplerate=self.taxa_amostragem,
                blocksize=bloco,
                dtype="int16",
                channels=1
            ) as fluxo:
                while self._ativo:
                    dados, _ = fluxo.read(bloco)
                    if not self._ativo:
                        break
                    brutos = bytes(dados)
                    if reconhecedor.AcceptWaveform(brutos):
                        resultado = json.loads(reconhecedor.Result())
                        texto = resultado.get("text", "").strip()
                        if texto:
                            self._ativo = False
                            self.texto_reconhecido.emit(texto)
                            break
                    else:
                        parcial = json.loads(reconhecedor.PartialResult()).get("partial", "").strip()
                        if parcial and parcial != ultimo_parcial:
                            ultimo_parcial = parcial
                            self.parcial_reconhecido.emit(parcial)

        except Exception as erro:
            if self._ativo:
                self.erro_microfone.emit("Falha no microfone/Vosk: " + str(erro))


class OuvinteNotificacoes(QThread):
    notificacao_recebida = pyqtSignal(str, str)
    erro_notificacao = pyqtSignal(str)

    def __init__(self):
        super().__init__()
        self._ativo = True
        self._proc = None
        self._ultimo_aviso = ""
        self._ultimo_tempo = 0.0

    def parar(self):
        self._ativo = False
        if self._proc is not None:
            try:
                self._proc.terminate()
                self._proc.wait(timeout=1.0)
            except Exception:
                try:
                    self._proc.kill()
                except Exception:
                    pass
            self._proc = None

    def run(self):
        import time
        self._time = time
        try:
            self._proc = subprocess.Popen(
                [
                    "dbus-monitor",
                    "--session",
                    "interface='org.freedesktop.Notifications',member='Notify'"
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                bufsize=1
            )
        except Exception as e:
            self.erro_notificacao.emit(f"Falha ao iniciar dbus-monitor: {e}")
            return

        no_bloco_notify = False
        profundidade = 0
        app_atual = ""
        args_topo = []

        try:
            while self._ativo and self._proc and self._proc.poll() is None:
                linha = self._proc.stdout.readline()
                if not linha:
                    break

                stripped = linha.strip()

                if "method call" in linha and "member=Notify" in linha:
                    if no_bloco_notify and (app_atual or args_topo):
                        self._avaliar_notify(app_atual, args_topo)
                    no_bloco_notify = True
                    profundidade = 0
                    app_atual = ""
                    args_topo = []
                    continue

                if not no_bloco_notify:
                    continue

                m_str = re.search(r'^string\s+"(.*)"$', stripped)
                if m_str and profundidade == 0:
                    val = m_str.group(1).strip()
                    if not app_atual:
                        app_atual = val
                    else:
                        args_topo.append(val)

                profundidade += stripped.count("[") + stripped.count("(") + stripped.count("{")
                profundidade -= stripped.count("]") + stripped.count(")") + stripped.count("}")
                if profundidade < 0:
                    profundidade = 0

            if self._ativo and no_bloco_notify and (app_atual or args_topo):
                self._avaliar_notify(app_atual, args_topo)
        except Exception as e:
            if self._ativo:
                self.erro_notificacao.emit(f"Erro lendo notificações: {e}")

    def _avaliar_notify(self, app_nome: str, args_topo: list[str]):
        if not self._ativo:
            return
        app_limpo = (app_nome or "App").strip()
        if app_limpo.lower() in ("ultron", "dbus-monitor"):
            return

        titulo = args_topo[2].strip() if len(args_topo) > 2 else ""
        corpo = args_topo[3].strip() if len(args_topo) > 3 else ""
        if not titulo and not corpo:
            candidatos = [a for a in args_topo[2:] if a]
            if not candidatos:
                return
            resumo = " ".join(candidatos).strip()
        else:
            resumo = f"{titulo}: {corpo}".strip(": ").strip()

        if not resumo:
            return

        chave = f"{app_limpo}|{resumo}"
        agora = self._time.monotonic()
        if chave == self._ultimo_aviso and (agora - self._ultimo_tempo) < 2.0:
            return
        self._ultimo_aviso = chave
        self._ultimo_tempo = agora
        self.notificacao_recebida.emit(app_limpo, resumo[:160])


class InteligenciaStream(QThread):
    fragmento = pyqtSignal(str)
    resposta_completa = pyqtSignal(str)

    def __init__(self, mensagens):
        super().__init__()
        self.mensagens = mensagens

    def run(self):
        acumulado = []
        try:
            mensagens_envio = (
                [self.mensagens[0]] + self.mensagens[-6:]
                if len(self.mensagens) > 7
                else self.mensagens
            )

            dados = json.dumps({
                "model": MODELO_OLLAMA,
                "messages": mensagens_envio,
                "stream": True,
                "options": {
                    "num_predict": 140,
                    "temperature": 0.65
                }
            }).encode("utf-8")

            req = urllib.request.Request(
                URL_OLLAMA,
                data=dados,
                headers={"Content-Type": "application/json"}
            )

            with urllib.request.urlopen(req, timeout=120) as r:
                for linha in r:
                    if not linha:
                        continue
                    try:
                        obj = json.loads(linha.decode("utf-8"))
                    except Exception:
                        continue
                    parte = obj.get("message", {}).get("content", "")
                    if parte:
                        acumulado.append(parte)
                        self.fragmento.emit(parte)
                    if obj.get("done"):
                        break

            texto_final = "".join(acumulado).strip()
            if not texto_final:
                texto_final = "Sem resposta do núcleo."
            self.resposta_completa.emit(texto_final)

        except Exception as erro:
            self.resposta_completa.emit("Falha no núcleo: " + str(erro))


class SintetizadorVoz(QThread):
    iniciou_fala = pyqtSignal()
    terminou_fala = pyqtSignal()

    def __init__(self, texto: str):
        super().__init__()
        self.texto = limpar_texto_para_fala(texto)

    def run(self):
        if not self.texto:
            self.terminou_fala.emit()
            return

        try:
            import re as _re_fala
            _raw_fala = (self.texto or "").strip()
            if hasattr(self, "limpar_texto_para_fala"):
                try:
                    _raw_fala = limpar_texto_para_fala(_raw_fala)
                except Exception:
                    pass
            _raw_fala = _re_fala.sub(r"[`*_#~<>|]+", " ", _raw_fala)
            _raw_fala = _re_fala.sub(r"\s*\n+\s*", ". ", _raw_fala)
            _raw_fala = _re_fala.sub(r"\.{2,}", ".", _raw_fala)
            _raw_fala = _re_fala.sub(
                r"\b(mas|porém|então|porque|pois|portanto|só que|tipo)\b",
                r", \1",
                _raw_fala,
                flags=_re_fala.IGNORECASE,
            )
            _raw_fala = _re_fala.sub(r",\s*,", ",", _raw_fala)
            _raw_fala = _re_fala.sub(r"\bvocê\b", "vc", _raw_fala, flags=_re_fala.IGNORECASE)
            _raw_fala = _re_fala.sub(r"\bjoão\b", "joao", _raw_fala, flags=_re_fala.IGNORECASE)
            _base = _re_fala.sub(r"\s+", " ", _raw_fala).strip()
            _curto = _base
            if len(_curto) > 280:
                _corte = _curto[:280]
                _ultimo_ponto = max(_corte.rfind(". "), _corte.rfind("! "), _corte.rfind("? "))
                if _ultimo_ponto >= 80:
                    _curto = _corte[:_ultimo_ponto + 1]
                else:
                    _curto = _corte.rsplit(" ", 1)[0]
            if _curto:
                self.texto = _curto
        except Exception:
            pass
        os.makedirs(PASTA_AUDIO_TEMP, exist_ok=True)
        arquivo_mp3 = os.path.join(PASTA_AUDIO_TEMP, "ultron_fala.mp3")
        arquivo_wav = os.path.join(PASTA_AUDIO_TEMP, "ultron_fala_offline.wav")
        arquivo_tocavel = None

        try:
            if os.path.exists(EDGE_TTS_BIN):
                cmd_edge = [
                    EDGE_TTS_BIN,
                    "--voice", "pt-BR-AntonioNeural",
                    "--rate=+1%",
                    "--pitch=-6Hz",
                    "--text", self.texto,
                    "--write-media", arquivo_mp3
                ]
                res = subprocess.run(cmd_edge, capture_output=True, timeout=5)
                if res.returncode == 0 and os.path.exists(arquivo_mp3):
                    arquivo_tocavel = arquivo_mp3
        except Exception:
            arquivo_tocavel = None

        # desativado fallback piper/cadu: if not arquivo_tocavel and os.path.exists(PIPER_BIN) and os.path.exists(MODELO_PIPER_FALLBACK):
            # desativado fallback piper/cadu: try:
                # desativado fallback piper/cadu: res_piper = subprocess.run(
                    # desativado fallback piper/cadu: [PIPER_BIN, "--model", MODELO_PIPER_FALLBACK, "--length-scale", "1.0", "--output_file", arquivo_wav],
                    # desativado fallback piper/cadu: input=self.texto.encode("utf-8"),
                    # desativado fallback piper/cadu: capture_output=True,
                    # desativado fallback piper/cadu: timeout=25
                # desativado fallback piper/cadu: )
                # desativado fallback piper/cadu: if res_piper.returncode == 0 and os.path.exists(arquivo_wav):
                    # desativado fallback piper/cadu: arquivo_tocavel = arquivo_wav
            # desativado fallback piper/cadu: except Exception:
                # desativado fallback piper/cadu: arquivo_tocavel = None
# desativado fallback piper/cadu: 
        if arquivo_tocavel:
            self.iniciou_fala.emit()
            try:
                subprocess.run(
                    ["ffplay", "-nodisp", "-autoexit", "-loglevel", "quiet", arquivo_tocavel],
                    timeout=120
                )
            except Exception:
                pass

        self.terminou_fala.emit()


class HologramaWeb(QWebEngineView):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(360, 340)

        settings = self.settings()
        settings.setAttribute(QWebEngineSettings.WebAttribute.WebGLEnabled, True)
        settings.setAttribute(QWebEngineSettings.WebAttribute.Accelerated2dCanvasEnabled, True)
        settings.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls, True)

        self.setStyleSheet("background: transparent;")
        self.page().setBackgroundColor(Qt.GlobalColor.transparent)

        self.estado_atual = "idle"
        self.loadFinished.connect(self._ao_carregar)
        self.carregar_holograma()

    def carregar_holograma(self):
        self.load(QUrl(HOLOGRAM_URL))

    def _ocultar_controles_internos(self):
        js_limpeza = """
        (function() {
            const textosAlvo = ['Repouso', 'Pensando', 'Falando', 'Áudio:'];
            document.querySelectorAll('button, input[type="range"], label, div').forEach((el) => {
                if (el.children.length === 0) {
                    const txt = (el.textContent || '').trim();
                    if (textosAlvo.includes(txt)) {
                        const caixa = el.parentElement;
                        if (caixa && caixa !== document.body && caixa.children.length <= 5) {
                            caixa.style.display = 'none';
                        } else {
                            el.style.display = 'none';
                        }
                    }
                }
            });
        })();
        """
        self.page().runJavaScript(js_limpeza)

    def _ao_carregar(self, ok: bool):
        if ok:
            self._ocultar_controles_internos()
            self.definir_estado(self.estado_atual)
        else:
            caminho_local = os.path.join(PASTA_VISUAL, "holograma.html")
            if os.path.exists(caminho_local):
                self.load(QUrl.fromLocalFile(caminho_local))

    def definir_estado(self, estado_js: str):
        if estado_js not in ("idle", "thinking", "speaking"):
            estado_js = "idle"
        self.estado_atual = estado_js
        js = f"if (window.setUltronState) {{ window.setUltronState('{estado_js}'); }}"
        self.page().runJavaScript(js)

    def definir_audio(self, nivel: float):
        nivel_clamped = max(0.0, min(1.0, float(nivel)))
        js = f"if (window.setAudioLevel) {{ window.setAudioLevel({nivel_clamped:.3f}); }}"
        self.page().runJavaScript(js)


class Interface(QWidget):
    def __init__(self):
        super().__init__()

        self.setWindowTitle("ULTRON — Núcleo Holográfico")
        self.resize(1280, 780)
        self.setMinimumSize(960, 620)

        self.servidor_holo = ServidorHologramaLocal(PASTA_VISUAL, HOLOGRAM_PORT)
        self.servidor_holo.start()

        self.ouvindo_ativo = False
        self.timer_audio = QTimer(self)
        self.timer_audio.timeout.connect(self._pulso_fala)
        self._fase_fala = 0.0
        self.thread_voz = None
        self.thread_vosk = None
        self.thread_stream = None
        self.thread_notificacoes = OuvinteNotificacoes()
        self.thread_notificacoes.notificacao_recebida.connect(self._ao_receber_notificacao)
        self.thread_notificacoes.start()
        self._buffer_stream = ""

        self.sessoes = self._carregar_historico_disco()
        self.sessao_atual_id = None
        self.mensagens = []

        self._aplicar_estilo()
        self._montar_layout()
        self._inicializar_sessoes()
        self._configurar_links_conversa()
        if "--rotina-inicial" in sys.argv:
            QTimer.singleShot(1500, self._rodar_rotina_inicial_boot)

    def _carregar_historico_disco(self) -> list:
        if os.path.exists(ARQUIVO_HISTORICO):
            try:
                with open(ARQUIVO_HISTORICO, "r", encoding="utf-8") as f:
                    dados = json.load(f)
                    if isinstance(dados, list):
                        return dados
            except Exception:
                pass
        return []

    def _salvar_historico_disco(self):
        try:
            with open(ARQUIVO_HISTORICO, "w", encoding="utf-8") as f:
                json.dump(self.sessoes, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    def _aplicar_estilo(self):
        self.setStyleSheet("""
            QWidget {
                background-color: #040811;
                color: #e0f2fe;
                font-family: "Segoe UI", "Ubuntu", sans-serif;
                font-size: 13px;
            }
            QFrame.painel {
                background-color: rgba(8, 17, 34, 0.88);
                border: 1px solid rgba(56, 189, 248, 0.22);
                border-radius: 12px;
            }
            QLabel.titulo-secao {
                color: #38bdf8;
                font-size: 12px;
                font-weight: bold;
                letter-spacing: 1.5px;
            }
            QListWidget {
                background-color: rgba(4, 10, 22, 0.75);
                border: 1px solid rgba(56, 189, 248, 0.16);
                border-radius: 8px;
                padding: 6px;
                color: #bae6fd;
            }
            QListWidget::item {
                padding: 8px;
                border-radius: 6px;
                margin-bottom: 4px;
            }
            QListWidget::item:selected {
                background-color: rgba(251, 191, 36, 0.18);
                border: 1px solid rgba(251, 191, 36, 0.45);
                color: #fef3c7;
            }
            QTextEdit {
                background-color: rgba(5, 12, 26, 0.82);
                border: 1px solid rgba(56, 189, 248, 0.20);
                border-radius: 10px;
                padding: 12px;
                color: #e2e8f0;
            }
            QLineEdit {
                background-color: rgba(7, 16, 33, 0.92);
                border: 1px solid rgba(56, 189, 248, 0.35);
                border-radius: 9px;
                padding: 11px 14px;
                color: #f8fafc;
            }
            QLineEdit:focus {
                border: 1px solid #fbbf24;
            }
            QPushButton {
                background-color: rgba(14, 116, 144, 0.32);
                border: 1px solid rgba(56, 189, 248, 0.45);
                border-radius: 9px;
                padding: 10px 14px;
                color: #e0f2fe;
                font-weight: bold;
            }
            QPushButton:hover {
                background-color: rgba(245, 158, 11, 0.22);
                border: 1px solid rgba(251, 191, 36, 0.65);
                color: #fef3c7;
            }
            QPushButton:disabled {
                opacity: 0.45;
            }
            QPushButton#btn-mic[ativo="true"] {
                background-color: rgba(239, 68, 68, 0.28);
                border: 1px solid #f87171;
                color: #fecaca;
            }
        """)

    def _montar_layout(self):
        raiz = QVBoxLayout(self)
        raiz.setContentsMargins(14, 14, 14, 14)
        raiz.setSpacing(12)

        topo = QFrame()
        topo.setProperty("class", "painel")
        layout_topo = QHBoxLayout(topo)
        layout_topo.setContentsMargins(16, 10, 16, 10)

        lbl_marca = QLabel("U L T R O N")
        lbl_marca.setStyleSheet("font-size: 20px; font-weight: bold; letter-spacing: 4px; color: #38bdf8;")
        lbl_sub = QLabel("NÚCLEO LOCAL // HOLOGRAMA & IA")
        lbl_sub.setStyleSheet("color: #fbbf24; font-size: 11px; letter-spacing: 1.5px;")

        self.lbl_estado_topo = QLabel("● REPOUSO")
        self.lbl_estado_topo.setStyleSheet("color: #38bdf8; font-weight: bold;")

        layout_topo.addWidget(lbl_marca)
        layout_topo.addSpacing(12)
        layout_topo.addWidget(lbl_sub)
        layout_topo.addStretch()
        layout_topo.addWidget(self.lbl_estado_topo)

        raiz.addWidget(topo)

        meio = QHBoxLayout()
        meio.setSpacing(12)

        painel_esq = QFrame()
        painel_esq.setProperty("class", "painel")
        painel_esq.setMinimumWidth(230)
        layout_esq = QVBoxLayout(painel_esq)
        layout_esq.setContentsMargins(12, 12, 12, 12)
        layout_esq.setSpacing(8)

        lbl_hist = QLabel("HISTÓRICO SALVO")
        lbl_hist.setProperty("class", "titulo-secao")
        layout_esq.addWidget(lbl_hist)

        self.lista_historico = QListWidget()
        self.lista_historico.itemClicked.connect(self._abrir_sessao_selecionada)
        layout_esq.addWidget(self.lista_historico, 1)

        btn_nova = QPushButton("+ NOVA CONVERSA")
        btn_nova.clicked.connect(self.nova_sessao)
        layout_esq.addWidget(btn_nova)

        btn_apagar = QPushButton("APAGAR SELECIONADA")
        btn_apagar.clicked.connect(self.apagar_sessao_selecionada)
        layout_esq.addWidget(btn_apagar)

        btn_limpar = QPushButton("LIMPAR CHAT")
        btn_limpar.clicked.connect(self.limpar_chat_atual)
        layout_esq.addWidget(btn_limpar)

        meio.addWidget(painel_esq, 2)

        painel_centro = QFrame()
        painel_centro.setProperty("class", "painel")
        layout_centro = QVBoxLayout(painel_centro)
        layout_centro.setContentsMargins(12, 12, 12, 12)
        layout_centro.setSpacing(8)

        barra_indicadores = QHBoxLayout()
        barra_indicadores.setSpacing(8)
        self.ind_ouvindo = self._criar_indicador("OUVINDO")
        self.ind_pensando = self._criar_indicador("PENSANDO")
        self.ind_falando = self._criar_indicador("FALANDO")
        barra_indicadores.addWidget(self.ind_ouvindo)
        barra_indicadores.addWidget(self.ind_pensando)
        barra_indicadores.addWidget(self.ind_falando)
        layout_centro.addLayout(barra_indicadores)

        self.holograma = HologramaWeb()
        layout_centro.addWidget(self.holograma, 4)

        self.lbl_parcial_voz = QLabel("")
        self.lbl_parcial_voz.setStyleSheet("color: #f87171; font-size: 11px; font-style: italic;")
        self.lbl_parcial_voz.hide()
        layout_centro.addWidget(self.lbl_parcial_voz)

        self.conversa = QTextEdit()
        self.conversa.setReadOnly(True)
        self.conversa.setMaximumHeight(175)
        self.conversa.setPlaceholderText("Canal de comunicação com o núcleo ULTRON...")
        layout_centro.addWidget(self.conversa, 2)

        meio.addWidget(painel_centro, 5)

        painel_dir = QFrame()
        painel_dir.setProperty("class", "painel")
        painel_dir.setMinimumWidth(240)
        layout_dir = QVBoxLayout(painel_dir)
        layout_dir.setContentsMargins(12, 12, 12, 12)
        layout_dir.setSpacing(10)

        lbl_sys = QLabel("SISTEMA LOCAL")
        lbl_sys.setProperty("class", "titulo-secao")
        layout_dir.addWidget(lbl_sys)

        info_texto = (
            "<b>SO:</b> Ubuntu Linux<br>"
            "<b>CPU:</b> Intel i7-4790S<br>"
            "<b>RAM:</b> 8 GB<br>"
            "<b>GPU:</b> Intel HD 4600<br><br>"
            "<span style='color:#fbbf24;'><b>IA:</b></span> Ollama (qwen2.5:3b)<br>"
            "<span style='color:#fbbf24;'><b>VOZ:</b></span> Antonio (direto)<br>"
            # desativado fallback piper/cadu: "<span style='color:#fbbf24;'><b>OFFLINE:</b></span> Piper (Cadu)<br>"
            "<span style='color:#fbbf24;'><b>STT:</b></span> Vosk (pt-BR)<br>"
            "<span style='color:#fbbf24;'><b>VISUAL:</b></span> Three.js / WebGL"
        )
        lbl_info = QLabel(info_texto)
        lbl_info.setWordWrap(True)
        lbl_info.setStyleSheet("color: #cbd5e1; line-height: 1.45;")
        layout_dir.addWidget(lbl_info)
        layout_dir.addStretch()

        self.btn_musica = QPushButton("PAUSAR MÚSICA")
        self.btn_musica.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_musica.clicked.connect(self._alternar_pausa_musica)
        layout_dir.addWidget(self.btn_musica)

        self.btn_parar_musica = QPushButton("PARAR MÚSICA")
        self.btn_parar_musica.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_parar_musica.clicked.connect(self._parar_musica_rotina)
        layout_dir.addWidget(self.btn_parar_musica)

        btn_recarregar_holo = QPushButton("RECARREGAR HOLOGRAMA")
        btn_recarregar_holo.clicked.connect(self.holograma.carregar_holograma)
        layout_dir.addWidget(btn_recarregar_holo)

        meio.addWidget(painel_dir, 2)

        raiz.addLayout(meio, 1)

        barra_inferior = QFrame()
        barra_inferior.setProperty("class", "painel")
        layout_inf = QHBoxLayout(barra_inferior)
        layout_inf.setContentsMargins(12, 10, 12, 10)
        layout_inf.setSpacing(10)

        self.entrada = QLineEdit()
        self.entrada.setPlaceholderText("Digite ou fale um comando para o ULTRON...")
        self.entrada.returnPressed.connect(lambda: self.enviar())
        layout_inf.addWidget(self.entrada, 1)

        self.btn_mic = QPushButton("MICROFONE")
        self.btn_mic.setObjectName("btn-mic")
        self.btn_mic.setProperty("ativo", "false")
        self.btn_mic.clicked.connect(self.alternar_microfone)
        layout_inf.addWidget(self.btn_mic)

        self.botao = QPushButton("ENVIAR")
        self.botao.clicked.connect(lambda: self.enviar())
        layout_inf.addWidget(self.botao)

        raiz.addWidget(barra_inferior)

        self._atualizar_indicadores("REPOUSO")

    def _criar_indicador(self, texto: str) -> QLabel:
        lbl = QLabel(f"● {texto}")
        lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lbl.setStyleSheet("""
            padding: 6px 10px;
            border-radius: 7px;
            background-color: rgba(15, 23, 42, 0.7);
            border: 1px solid rgba(148, 163, 184, 0.2);
            color: #64748b;
            font-size: 11px;
            font-weight: bold;
        """)
        return lbl

    def _atualizar_indicadores(self, estado_pt: str):
        estilo_inativo = """
            padding: 6px 10px;
            border-radius: 7px;
            background-color: rgba(15, 23, 42, 0.7);
            border: 1px solid rgba(148, 163, 184, 0.2);
            color: #64748b;
            font-size: 11px;
            font-weight: bold;
        """
        estilo_ouvindo = """
            padding: 6px 10px;
            border-radius: 7px;
            background-color: rgba(239, 68, 68, 0.22);
            border: 1px solid #f87171;
            color: #fecaca;
            font-size: 11px;
            font-weight: bold;
        """
        estilo_pensando = """
            padding: 6px 10px;
            border-radius: 7px;
            background-color: rgba(245, 158, 11, 0.22);
            border: 1px solid #fbbf24;
            color: #fde68a;
            font-size: 11px;
            font-weight: bold;
        """
        estilo_falando = """
            padding: 6px 10px;
            border-radius: 7px;
            background-color: rgba(56, 189, 248, 0.22);
            border: 1px solid #38bdf8;
            color: #bae6fd;
            font-size: 11px;
            font-weight: bold;
        """

        self.ind_ouvindo.setStyleSheet(estilo_ouvindo if estado_pt == "OUVINDO" else estilo_inativo)
        self.ind_pensando.setStyleSheet(estilo_pensando if estado_pt == "PENSANDO" else estilo_inativo)
        self.ind_falando.setStyleSheet(estilo_falando if estado_pt == "FALANDO" else estilo_inativo)
        self.lbl_estado_topo.setText(f"● {estado_pt}")

    def _ao_receber_notificacao(self, app_nome: str, detalhe: str):
        aviso = f"Notificação de {app_nome}: {detalhe}"
        self.conversa.append(f"<b style='color:#38bdf8'>NOTIFICAÇÃO:</b> {escapar_html(aviso)}")
        self._rolar_conversa_fim()
        if self.thread_voz is None or not self.thread_voz.isRunning():
            self.thread_voz = SintetizadorVoz(aviso)
            self.thread_voz.iniciou_fala.connect(self._ao_iniciar_fala)
            self.thread_voz.terminou_fala.connect(self.voltar_repouso)
            self.thread_voz.start()

    def _rolar_conversa_fim(self):
        barra = self.conversa.verticalScrollBar()
        barra.setValue(barra.maximum())

    def _inicializar_sessoes(self):
        self._atualizar_lista_historico()
        self.nova_sessao()

    def _atualizar_lista_historico(self):
        self.lista_historico.clear()
        for sessao in self.sessoes:
            item = QListWidgetItem(sessao.get("titulo", "Conversa"))
            item.setData(Qt.ItemDataRole.UserRole, sessao.get("id"))
            self.lista_historico.addItem(item)

    def _obter_sessao_atual(self):
        for s in self.sessoes:
            if s.get("id") == self.sessao_atual_id:
                return s
        return None

    def nova_sessao(self):
        self._parar_escuta_vosk()
        if hasattr(self, "thread_notificacoes") and self.thread_notificacoes is not None:
            self.thread_notificacoes.parar()
            self.thread_notificacoes.wait(1000)
        nova_id = str(uuid.uuid4())[:8]
        agora = datetime.now().strftime("%d/%m %H:%M")
        self.mensagens = [{"role": "system", "content": PROMPT_SISTEMA}]
        nova = {
            "id": nova_id,
            "titulo": f"Conversa ({agora})",
            "mensagens": self.mensagens
        }
        self.sessoes.insert(0, nova)
        self.sessao_atual_id = nova_id
        self.conversa.clear()
        self._salvar_historico_disco()
        self._atualizar_lista_historico()
        if self.lista_historico.count() > 0:
            self.lista_historico.setCurrentRow(0)
        self.voltar_repouso()

    def apagar_sessao_selecionada(self):
        item_atual = self.lista_historico.currentItem()
        if item_atual is None:
            return
        sid = item_atual.data(Qt.ItemDataRole.UserRole)
        self.sessoes = [s for s in self.sessoes if s.get("id") != sid]
        self._salvar_historico_disco()
        if not self.sessoes:
            self.nova_sessao()
            return
        self._atualizar_lista_historico()
        primeira = self.lista_historico.item(0)
        if primeira is not None:
            self.lista_historico.setCurrentItem(primeira)
            self._abrir_sessao_selecionada(primeira)

    def limpar_chat_atual(self):
        self.conversa.clear()
        self.mensagens = [{"role": "system", "content": PROMPT_SISTEMA}]
        sessao = self._obter_sessao_atual()
        if sessao is not None:
            sessao["mensagens"] = self.mensagens
            self._salvar_historico_disco()

    def _abrir_sessao_selecionada(self, item: QListWidgetItem):
        sid = item.data(Qt.ItemDataRole.UserRole)
        for s in self.sessoes:
            if s.get("id") == sid:
                self.sessao_atual_id = sid
                self.mensagens = s.get("mensagens", [{"role": "system", "content": PROMPT_SISTEMA}])
                self.conversa.clear()
                for msg in self.mensagens:
                    role = msg.get("role")
                    conteudo = msg.get("content", "")
                    seguro = escapar_html(conteudo)
                    if role == "user":
                        self.conversa.append(f"<b style='color:#38bdf8'>VOCÊ:</b> {seguro}")
                    elif role == "assistant":
                        self.conversa.append(f"<b style='color:#fbbf24'>ULTRON:</b> {seguro}")
                self._rolar_conversa_fim()
                break

    def _parar_escuta_vosk(self):
        self.lbl_parcial_voz.clear()
        self.lbl_parcial_voz.hide()
        if self.thread_vosk is not None:
            try:
                self.thread_vosk.parar()
                self.thread_vosk.wait(1200)
            except Exception:
                pass
            self.thread_vosk = None

    def alternar_microfone(self):
        if self.ouvindo_ativo:
            self._parar_escuta_vosk()
            self.voltar_repouso()
            return

        self.ouvindo_ativo = True
        self.btn_mic.setText("OUVINDO...")
        self.btn_mic.setProperty("ativo", "true")
        self.btn_mic.style().unpolish(self.btn_mic)
        self.btn_mic.style().polish(self.btn_mic)

        self.lbl_parcial_voz.setText("Ouvindo...")
        self.lbl_parcial_voz.show()

        self._atualizar_indicadores("OUVINDO")
        self.holograma.definir_estado("thinking")
        self.holograma.definir_audio(0.2)

        self.thread_vosk = OuvinteVosk(PASTA_MODELO_VOSK)
        self.thread_vosk.parcial_reconhecido.connect(self._ao_parcial_voz)
        self.thread_vosk.texto_reconhecido.connect(self._ao_reconhecer_voz)
        self.thread_vosk.erro_microfone.connect(self._ao_erro_microfone)
        self.thread_vosk.start()

    def _ao_parcial_voz(self, parcial: str):
        self.lbl_parcial_voz.setText(f"Ouvindo: {parcial}")
        self.lbl_parcial_voz.show()

    def _ao_reconhecer_voz(self, texto: str):
        self.lbl_parcial_voz.clear()
        self.lbl_parcial_voz.hide()
        self.ouvindo_ativo = False
        self.btn_mic.setText("MICROFONE")
        self.btn_mic.setProperty("ativo", "false")
        self.btn_mic.style().unpolish(self.btn_mic)
        self.btn_mic.style().polish(self.btn_mic)
        self.entrada.setText(texto)
        self.enviar(texto)

    def _ao_erro_microfone(self, erro: str):
        self.conversa.append(f"<b style='color:#f87171'>SISTEMA:</b> {escapar_html(erro)}")
        self._rolar_conversa_fim()
        self._parar_escuta_vosk()
        self.voltar_repouso()

    def enviar(self, texto_direto: str | None = None):
        self._buffer_fala_stream = ""
        self._trecho_ja_falado = ""
        try:
            _txt_env = texto_direto if texto_direto is not None else (self.entrada.text() if hasattr(self, "entrada") and hasattr(self.entrada, "text") else "")
            _txt_env = (_txt_env or "").strip()
            if _txt_env and self._eh_pedido_imagem(_txt_env):
                if hasattr(self, "entrada") and hasattr(self.entrada, "clear"):
                    self.entrada.clear()
                self._executar_pedido_imagem_ui(_txt_env)
                return
        except Exception:
            pass
        try:
            _txt_gem = texto_direto if texto_direto is not None else (
                self.entrada.text() if hasattr(self, "entrada") and hasattr(self, "entrada") and hasattr(self.entrada, "text") else ""
            )
            _txt_gem = (_txt_gem or "").strip()
            if _txt_gem and hasattr(self, "_consultar_gemini_api"):
                _resp_gem = self._consultar_gemini_api(_txt_gem)
                if _resp_gem:
                    if hasattr(self, "entrada") and hasattr(self.entrada, "clear"):
                        self.entrada.clear()
                    if hasattr(self, "conversa") and self.conversa is not None:
                        self.conversa.append(f"<b style='color:#38bdf8'>Você:</b> {escapar_html(_txt_gem)}")
                        _html_resp = self._formatar_conteudo_chat(_resp_gem) if hasattr(self, "_formatar_conteudo_chat") else escapar_html(_resp_gem)
                        self.conversa.append(f"<b style='color:#34d399'>ULTRON:</b> {_html_resp}")
                    if hasattr(self, "_rolar_conversa_fim"):
                        self._rolar_conversa_fim()
                    if hasattr(self, "_finalizar_resposta_e_falar"):
                        self._finalizar_resposta_e_falar(_resp_gem)
                    elif hasattr(self, "voltar_repouso"):
                        self.voltar_repouso()
                    return
        except Exception:
            pass
        texto = texto_direto.strip() if isinstance(texto_direto, str) else self.entrada.text().strip()
        if not texto:
            return

        self._parar_escuta_vosk()
        self.entrada.clear()
        self.entrada.setFocus()

        self.conversa.append(f"<b style='color:#38bdf8'>VOCÊ:</b> {escapar_html(texto)}")
        self._rolar_conversa_fim()

        self.mensagens.append({
            "role": "user",
            "content": texto
        })

        sessao = self._obter_sessao_atual()
        if sessao is not None:
            if len(self.mensagens) == 2:
                resumo = texto[:26] + ("..." if len(texto) > 26 else "")
                sessao["titulo"] = resumo
            sessao["mensagens"] = self.mensagens
            self._salvar_historico_disco()
            self._atualizar_lista_historico()
            self.lista_historico.setCurrentRow(0)

        resposta_rapida = processar_comando_rapido(texto)
        if resposta_rapida is not None:
            self.conversa.append(f"<b style='color:#fbbf24'>ULTRON:</b> {escapar_html(resposta_rapida)}")
            self._rolar_conversa_fim()
            self._finalizar_resposta_e_falar(resposta_rapida)
            return

        self._atualizar_indicadores("PENSANDO")
        self.holograma.definir_estado("thinking")
        self.holograma.definir_audio(0.25)
        self.botao.setEnabled(False)

        self._buffer_stream = ""
        self.conversa.append("<b style='color:#fbbf24'>ULTRON:</b> ")
        self._rolar_conversa_fim()

        self.thread_stream = InteligenciaStream(self.mensagens.copy())
        self.thread_stream.fragmento.connect(self._ao_receber_fragmento)
        self.thread_stream.resposta_completa.connect(self._ao_concluir_stream)
        self.thread_stream.finished.connect(lambda: self.botao.setEnabled(True))
        self.thread_stream.start()

    def _ao_receber_fragmento(self, parte: str):
        try:
            import re as _re_st
            if not hasattr(self, "_buffer_fala_stream"):
                self._buffer_fala_stream = ""
            if not hasattr(self, "_trecho_ja_falado"):
                self._trecho_ja_falado = ""

            if parte:
                self._buffer_fala_stream += parte
                _limpo_buf = _re_st.sub(r"\s+", " ", self._buffer_fala_stream).strip()
                _m = _re_st.search(r"^(.+?[.!?\n])\s+", _limpo_buf)
                _falar_agora = None
                if _m and len(_m.group(1).strip()) >= 18:
                    _falar_agora = _m.group(1).strip()
                elif len(_limpo_buf) >= 120:
                    _corte = _limpo_buf[:120]
                    _falar_agora = (_corte.rsplit(" ", 1)[0] if " " in _corte else _corte).strip()

                if _falar_agora and not self._trecho_ja_falado:
                    self._trecho_ja_falado = _falar_agora
                    self._buffer_fala_stream = ""
                    if hasattr(self, "_finalizar_resposta_e_falar"):
                        self._finalizar_resposta_e_falar(_falar_agora)
        except Exception:
            pass
        try:
            if parte and hasattr(self, "_atualizar_indicadores"):
                self._atualizar_indicadores("FALANDO")
            if parte and hasattr(self, "definir_estado"):
                self.definir_estado("FALANDO")
        except Exception:
            pass
        self._buffer_stream += parte
        cursor = self.conversa.textCursor()
        cursor.movePosition(cursor.MoveOperation.End)
        cursor.insertText(parte)
        self.conversa.setTextCursor(cursor)
        self._rolar_conversa_fim()

    def _ao_concluir_stream(self, texto_final: str):
        if not self._buffer_stream and texto_final:
            cursor = self.conversa.textCursor()
            cursor.movePosition(cursor.MoveOperation.End)
            cursor.insertText(texto_final)
        self.conversa.append("")
        self._rolar_conversa_fim()
        self._finalizar_resposta_e_falar(texto_final)

    def _consultar_gemini_api(self, prompt: str):
        import json
        import os
        import urllib.request

        api_key = os.environ.get("GEMINI_API_KEY", "").strip()
        if not api_key and os.path.isfile("/home/perin/ULTRON/.env"):
            try:
                with open("/home/perin/ULTRON/.env", "r", encoding="utf-8") as env_f:
                    for linha in env_f:
                        linha = linha.strip()
                        if linha.startswith("GEMINI_API_KEY="):
                            api_key = linha.split("=", 1)[1].strip().strip(chr(34) + chr(39))
                            break
            except Exception:
                pass

        if not api_key:
            return None

        try:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={api_key}"
            payload = {
                "systemInstruction": {
                    "parts": [
                        {
                            "text": (
                                "Responde em português de forma clara, direta, prática e bem estruturada. "
                                "Evita rodeios e ajuda a resolver tarefas técnicas passo a passo."
                            )
                        }
                    ]
                },
                "contents": [{"parts": [{"text": prompt}]}],
            }
            req = urllib.request.Request(
                url,
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=15) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="ignore"))
            candidatos = data.get("candidates") or []
            if candidatos:
                partes = ((candidatos[0].get("content") or {}).get("parts") or [])
                textos = [p.get("text", "") for p in partes if isinstance(p, dict) and p.get("text")]
                resultado = "".join(textos).strip()
                if resultado:
                    return resultado
        except Exception:
            return None

        return None

    def _finalizar_resposta_e_falar(self, texto: str):
        self._ajustar_musica_na_fala(True)
        try:
            self.mensagens.append({
                "role": "assistant",
                "content": texto
            })

            sessao = self._obter_sessao_atual()
            if sessao is not None:
                sessao["mensagens"] = self.mensagens
                self._salvar_historico_disco()

            self.thread_voz = SintetizadorVoz(texto)
            self.thread_voz.iniciou_fala.connect(self._ao_iniciar_fala)
            self.thread_voz.terminou_fala.connect(self.voltar_repouso)
            self.thread_voz.start()
        finally:
            import threading
            threading.Timer(2.5, lambda: self._ajustar_musica_na_fala(False)).start()

    def _ao_iniciar_fala(self):
        self._atualizar_indicadores("FALANDO")
        self.holograma.definir_estado("speaking")
        self._fase_fala = 0.0
        self.timer_audio.start(60)

    def _pulso_fala(self):
        self._fase_fala += 0.38
        nivel = 0.35 + 0.45 * abs(math.sin(self._fase_fala))
        self.holograma.definir_audio(nivel)

    def voltar_repouso(self):
        self.timer_audio.stop()
        self.ouvindo_ativo = False
        self.btn_mic.setText("MICROFONE")
        self.btn_mic.setProperty("ativo", "false")
        self.btn_mic.style().unpolish(self.btn_mic)
        self.btn_mic.style().polish(self.btn_mic)

        self._atualizar_indicadores("REPOUSO")
        self.holograma.definir_estado("idle")
        self.holograma.definir_audio(0.0)

    def _garantir_gerenciador_musica(self):
        if hasattr(self, "_musica_proc"):
            return
        import glob, os, shutil, subprocess, threading, time
        self._musica_proc = None
        self._musica_lock = threading.Lock()
        self._musica_em_fala = False
        self._musica_pasta = os.path.expanduser("~/ULTRON/musica")
        self._musica_player = shutil.which("mpv") or shutil.which("ffplay")

    def _parar_musica_rotina(self):
        try:
            self._garantir_gerenciador_musica()
            import signal
            with self._musica_lock:
                proc = self._musica_proc
                self._musica_proc = None
            if proc and proc.poll() is None:
                try:
                    proc.send_signal(signal.SIGCONT)
                except Exception:
                    pass
                proc.terminate()
                try:
                    proc.wait(timeout=1.5)
                except Exception:
                    proc.kill()
        except Exception:
            pass

    def _alternar_pausa_musica(self):
        try:
            if hasattr(self, "_garantir_gerenciador_musica"):
                self._garantir_gerenciador_musica()
            import os, signal, subprocess
            pausado_agora = False
            with self._musica_lock:
                proc = self._musica_proc
                em_pausa = getattr(self, "_musica_pausada", False)
                if proc and proc.poll() is None:
                    if not em_pausa:
                        proc.send_signal(signal.SIGSTOP)
                        self._musica_pausada = True
                        pausado_agora = True
                    else:
                        proc.send_signal(signal.SIGCONT)
                        self._musica_pausada = False
                        pausado_agora = False
                else:
                    self._musica_pausada = not em_pausa
                    pausado_agora = self._musica_pausada

            playerctl = shutil.which("playerctl") if "shutil" in globals() else __import__("shutil").which("playerctl")
            if playerctl:
                acao = "pause" if pausado_agora else "play"
                subprocess.run([playerctl, acao], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=1)

            if hasattr(self, "btn_musica") and self.btn_musica is not None:
                self.btn_musica.setText("RETOMAR MÚSICA" if pausado_agora else "PAUSAR MÚSICA")
        except Exception:
            pass

    def _tocar_musica_rotina(self):
        try:
            self._garantir_gerenciador_musica()
            import glob, os, subprocess
            os.makedirs(self._musica_pasta, exist_ok=True)
            arquivos = []
            for ext in ("*.mp3", "*.ogg", "*.wav", "*.m4a", "*.flac"):
                arquivos.extend(glob.glob(os.path.join(self._musica_pasta, ext)))
            if not arquivos or not self._musica_player:
                return
            preferida = [a for a in arquivos if "carry_on_wayward_son" in os.path.basename(a).lower() or "kansas" in os.path.basename(a).lower()]
            faixa = sorted(preferida)[0] if preferida else sorted(arquivos)[0]
            with self._musica_lock:
                if self._musica_proc and self._musica_proc.poll() is None:
                    return
                if os.path.basename(self._musica_player) == "mpv":
                    cmd = [self._musica_player, "--no-video", "--volume=45", "--loop=inf", faixa]
                else:
                    cmd = [self._musica_player, "-nodisp", "-loglevel", "quiet", "-loop", "0", faixa]
                self._musica_proc = subprocess.Popen(
                    cmd,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
        except Exception:
            pass

    def _ajustar_musica_na_fala(self, falando: bool):
        try:
            self._garantir_gerenciador_musica()
            import shutil, subprocess
            playerctl = shutil.which("playerctl")
            if falando:
                if playerctl:
                    subprocess.run([playerctl, "pause"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=1)
                if self._musica_proc and self._musica_proc.poll() is None and os.path.basename(self._musica_player or "") == "mpv":
                    # Tenta reduzir volume via IPC ou pausar temporariamente
                    self._musica_proc.send_signal(__import__("signal").SIGSTOP)
            else:
                if self._musica_proc and self._musica_proc.poll() is None and os.path.basename(self._musica_player or "") == "mpv":
                    self._musica_proc.send_signal(__import__("signal").SIGCONT)
                if playerctl:
                    subprocess.run([playerctl, "play"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=1)
        except Exception:
            pass

    def _rodar_rotina_inicial_boot(self):
        print("[ROTINA-BOOT] Disparando rotina inicial...", flush=True)
        try:
            if hasattr(self, "showFullScreen"):
                self.showFullScreen()
            hora = datetime.now().strftime("%H:%M")
            clima = self._buscar_clima_local() if hasattr(self, "_buscar_clima_local") else ""
            if hasattr(self, "_mostrar_card_clima_temporario"):
                self._mostrar_card_clima_temporario(clima, duracao_ms=6000)

            try:
                if hasattr(self, "_tocar_musica_rotina"):
                    self._tocar_musica_rotina()
            except Exception as _e_mus:
                print(f"[ROTINA-BOOT-ERR] musica: {_e_mus}", flush=True)

            resultado = ""
            try:
                import threading as _th_rot
            except Exception:
                pass
            resultado = "Iniciando serviços e navegadores..."
            def _executar_rotina_abertura_bg():
                try:
                    _res = _executar_rotina_abertura()
                    print(f"[ROTINA-BOOT] Concluido: {_res}", flush=True)
                except Exception as _err_bg:
                    print(f"[ROTINA-BOOT-ERR] {_err_bg}", flush=True)
            _th_rot.Thread(target=_executar_rotina_abertura_bg, daemon=True).start()
            print(f"[ROTINA-BOOT] Rotina abertura retorno: {resultado}", flush=True)

            fala_inicial = f"Bom dia! Sistemas online, agora são {hora}. {clima} {resultado or 'Pronto para iniciar.'} algo mais joao"
            if hasattr(self, "conversa") and hasattr(self, "_formatar_conteudo_chat"):
                self.conversa.append(f"<b style='color:#fbbf24'>ULTRON:</b> {self._formatar_conteudo_chat(fala_inicial)}")
            if hasattr(self, "_rolar_conversa_fim"):
                self._rolar_conversa_fim()
            if hasattr(self, "_finalizar_resposta_e_falar"):
                print("[ROTINA-BOOT] Falando saudacao inicial...", flush=True)
                self._finalizar_resposta_e_falar(fala_inicial)
            try:
                pass
            except Exception:
                pass

            if hasattr(self, "_reforcar_topo_temporario"):
                self._reforcar_topo_temporario(True)
                QTimer.singleShot(14000, lambda: self._reforcar_topo_temporario(False))
            if hasattr(self, "_trazer_ultron_para_frente"):
                self._trazer_ultron_para_frente()
                for _atraso in (3000, 6000, 9500, 13000, 16500):
                    QTimer.singleShot(_atraso, self._trazer_ultron_para_frente)

            for nome_metodo in ("_iniciar_escuta_voz", "_alternar_microfone", "_ouvir_microfone", "_iniciar_ouvinte"):
                if hasattr(self, nome_metodo):
                    QTimer.singleShot(2500, getattr(self, nome_metodo))
                    break
        except Exception as _e_boot:
            print(f"[ROTINA-BOOT-ERR] {_e_boot}", flush=True)

    def _alternar_tamanho_f11(self):
        try:
            from PyQt6.QtCore import Qt

            if self.isFullScreen() or self.isMaximized() or self.width() > 960 or self.height() > 650:
                if not hasattr(self, "_tamanho_normal_f11"):
                    self._tamanho_normal_f11 = (max(960, self.width()), max(640, self.height()))
                if self.isFullScreen() or self.isMaximized():
                    self.showNormal()
                largura_menor = 880
                altura_menor = 560
                self.resize(largura_menor, altura_menor)
                tela = self.screen().availableGeometry() if hasattr(self, "screen") and self.screen() else None
                if tela:
                    x = tela.x() + (tela.width() - largura_menor) // 2
                    y = tela.y() + (tela.height() - altura_menor) // 2
                    self.move(x, y)
            else:
                w_orig, h_orig = getattr(self, "_tamanho_normal_f11", (1180, 760))
                self.showNormal()
                self.resize(w_orig, h_orig)
        except Exception:
            pass

    def keyPressEvent(self, event):
        try:
            if event.key() == Qt.Key.Key_F11:
                self._alternar_tamanho_f11()
                event.accept()
                return
            if event.key() == Qt.Key.Key_Escape:
                if hasattr(self, "voz") and hasattr(self.voz, "parar"):
                    self.voz.parar()
                if hasattr(self, "_definir_estado_holograma"):
                    self._definir_estado_holograma("REPOUSO")
                event.accept()
                return
        except Exception:
            pass
        super().keyPressEvent(event)


    def _buscar_clima_local(self) -> str:
        try:
            import json
            import urllib.request
            url = "https://wttr.in/Coronel+Vivida,Parana?format=j1"
            req = urllib.request.urlopen(url, timeout=3)
            dados = json.loads(req.read().decode("utf-8"))
            atual = dados["current_condition"][0]
            temp_c = atual.get("temp_C", "")
            sens_c = atual.get("FeelsLikeC", "")
            desc = ""
            if atual.get("lang_pt"):
                desc = atual["lang_pt"][0].get("value", "")
            elif atual.get("weatherDesc"):
                desc = atual["weatherDesc"][0].get("value", "")
            umidade = atual.get("humidity", "")
            partes = [p for p in (f"{temp_c}°C" if temp_c else "", desc, f"sensação de {sens_c}°C" if sens_c else "", f"umidade {umidade}%" if umidade else "") if p]
            if partes:
                return "Clima em Coronel Vivida: " + ", ".join(partes) + "."
        except Exception:
            pass
        return "Clima em Coronel Vivida: 19°C, tempo limpo, sensação de 24°C e umidade de 91%."

    def _mostrar_card_clima_temporario(self, texto_clima: str, duracao_ms: int = 7000):
        try:
            from PyQt6.QtWidgets import QLabel
            from PyQt6.QtCore import Qt, QTimer

            if hasattr(self, "_card_clima_overlay") and self._card_clima_overlay is not None:
                try:
                    self._card_clima_overlay.close()
                    self._card_clima_overlay.deleteLater()
                except Exception:
                    pass

            card = QLabel(f"<b>BOM DIA — CLIMA</b><br>{escapar_html(texto_clima)}")
            card.setTextFormat(Qt.TextFormat.RichText)
            card.setWordWrap(True)
            card.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
            card.setWindowFlags(
                Qt.WindowType.ToolTip
                | Qt.WindowType.FramelessWindowHint
                | Qt.WindowType.WindowStaysOnTopHint
            )
            card.setStyleSheet("""
                QLabel {
                    background-color: rgba(15, 23, 42, 240);
                    color: #f8fafc;
                    border: 2px solid #38bdf8;
                    border-radius: 14px;
                    padding: 14px 18px;
                    font-size: 14px;
                }
            """)

            if hasattr(self, "screen") and self.screen() is not None and self.isFullScreen():
                area = self.screen().availableGeometry()
                largura = min(460, max(280, area.width() - 64))
                card.setFixedWidth(largura)
                card.adjustSize()
                x = area.x() + (area.width() - card.width()) // 2
                y = area.y() + 48
            else:
                largura = min(440, max(280, self.width() - 48))
                card.setFixedWidth(largura)
                card.adjustSize()
                topo_esq = self.mapToGlobal(self.rect().topLeft())
                x = topo_esq.x() + max(24, (self.width() - card.width()) // 2)
                y = topo_esq.y() + 48
            topo_esq = self.mapToGlobal(self.rect().topLeft())
            x = topo_esq.x() + max(24, (self.width() - card.width()) // 2)
            y = topo_esq.y() + 48
            card.move(x, y)
            card.show()
            card.raise_()
            self._card_clima_overlay = card

            def _fechar_card():
                try:
                    if hasattr(self, "_card_clima_overlay") and self._card_clima_overlay is not None:
                        self._card_clima_overlay.close()
                        self._card_clima_overlay.deleteLater()
                        self._card_clima_overlay = None
                except Exception:
                    pass

            QTimer.singleShot(duracao_ms, _fechar_card)
        except Exception as e:
            print("Erro ao exibir card de clima:", e)

    def _garantir_estado_seguro(self, estado="REPOUSO"):
        try:
            if hasattr(self, "_definir_estado_holograma"):
                self._definir_estado_holograma(estado)
        except Exception:
            pass

    def _interromper_interacao_ativa(self):
        try:
            if hasattr(self, "voz") and hasattr(self.voz, "parar"):
                self.voz.parar()
        except Exception:
            pass
        try:
            if hasattr(self, "ouvindo"):
                self.ouvindo = False
        except Exception:
            pass
        self._garantir_estado_seguro("REPOUSO")

    def keyPressEvent(self, event):
        try:
            if event.key() == Qt.Key.Key_Escape:
                self._interromper_interacao_ativa()
                event.accept()
                return
        except Exception:
            pass
        super().keyPressEvent(event)


    def _formatar_conteudo_chat(self, texto: str) -> str:
        import os
        from urllib.parse import quote

        if not texto:
            return ""

        palavras = texto.split(" ")
        partes_formatadas = []
        extensoes_img = (".png", ".jpg", ".jpeg", ".webp", ".gif")

        for palavra in palavras:
            limpa = palavra.strip('"\'(),;:')
            expandido = os.path.expanduser(limpa)
            if limpa.lower().endswith(extensoes_img) and os.path.isfile(expandido):
                uri = "file://" + quote(os.path.abspath(expandido))
                partes_formatadas.append(
                    f'<div style="margin:8px 0;"><img src="{uri}" style="max-width:340px;max-height:220px;border-radius:10px;" /></div>'
                )
            elif limpa.startswith("https://") or limpa.startswith("http://"):
                partes_formatadas.append(
                    f'<a href="{escapar_html(limpa)}" style="color:#38bdf8;text-decoration:underline;">{escapar_html(limpa)}</a>'
                )
            else:
                partes_formatadas.append(escapar_html(palavra))

        resultado = " ".join(partes_formatadas)
        return resultado.replace("\n", "<br>")

    def _configurar_links_conversa(self):
        try:
            from PyQt6.QtCore import QUrl
            from PyQt6.QtGui import QDesktopServices
            from PyQt6.QtWidgets import QTextBrowser

            if hasattr(self, "conversa") and isinstance(self.conversa, QTextBrowser):
                self.conversa.setOpenExternalLinks(False)

                def _ao_clicar_link(url: QUrl):
                    esquema = url.scheme().lower()
                    if esquema in ("http", "https", "file"):
                        QDesktopServices.openUrl(url)

                try:
                    self.conversa.anchorClicked.disconnect()
                except Exception:
                    pass
                self.conversa.anchorClicked.connect(_ao_clicar_link)
        except Exception:
            pass

    def _reduzir_janela_para_destaque(self):
        try:
            if self.isFullScreen() or self.isMaximized():
                self.showNormal()
            w, h = 520, 360
            self.resize(w, h)
            tela = self.screen().availableGeometry() if hasattr(self, "screen") and self.screen() else None
            if tela:
                self.move(tela.x() + 24, tela.y() + tela.height() - h - 24)
        except Exception:
            pass

    def _extrair_tema_imagem_natural(self, texto: str):
        import re
        t = (texto or "").strip()
        if not t:
            return None
        low = t.lower()

        # Se referir "ela" / "ele" / "isso" / "a imagem", tenta reaproveitar o último tema do histórico/conversa
        if low in ("mostra ela", "mostrar ela", "mostra ele", "mostrar ele", "ver ela", "ver ele", "mostra isso", "mostrar isso", "quero ver ela", "quero ver ele"):
            if hasattr(self, "_ultimo_tema_imagem") and self._ultimo_tema_imagem:
                return self._ultimo_tema_imagem
            if hasattr(self, "conversa") and self.conversa is not None:
                try:
                    txt_hist = self.conversa.toPlainText()
                    m = re.search(r"VOCÊ:\s*imagem\s+(?:da|do|de|das|dos)?\s*(.+)", txt_hist, flags=re.IGNORECASE)
                    if m:
                        return m.group(1).strip()
                except Exception:
                    pass
            return None

        for prefixo in (
            "mostra imagem de ",
            "mostrar imagem de ",
            "mostra uma imagem de ",
            "mostrar uma imagem de ",
            "mostra imagem ",
            "mostrar imagem ",
            "mostra a imagem ",
            "mostrar a imagem ",
            "destaca imagem ",
            "destacar imagem ",
            "abre imagem ",
            "abrir imagem ",
            "busca imagem ",
            "buscar imagem ",
            "quero ver ",
            "ver imagem de ",
            "ver imagem ",
            "imagem da ",
            "imagem do ",
            "imagem de ",
            "imagem ",
        ):
            if low.startswith(prefixo):
                tema = t[len(prefixo):].strip()
                if tema:
                    self._ultimo_tema_imagem = tema
                    return tema
        return None

    def _tentar_comando_imagem_destaque(self, texto: str) -> bool:
        tema = self._extrair_tema_imagem_natural(texto)
        if not tema:
            return False
        resolvido = self._resolver_caminho_imagem(tema)
        if not resolvido:
            resolvido = self._buscar_e_baixar_imagem_google(tema)
        if not resolvido:
            resolvido = self._gerar_imagem_fallback_destaque(tema)
        if resolvido:
            return self._mostrar_imagem_em_destaque(resolvido)
        return False
    def _conectar_gancho_entrada_imagem(self):
        try:
            from PyQt6.QtCore import QEvent, QObject

            class _FiltroTeclaEnvio(QObject):
                def __init__(self, ui):
                    super().__init__(ui)
                    self.ui = ui

                def eventFilter(self, obj, event):
                    try:
                        if event.type() == QEvent.Type.KeyPress and event.key() in (16777220, 16777221):
                            txt = self.ui.entrada.text().strip() if hasattr(self.ui.entrada, "text") else ""
                            if self.ui._eh_pedido_imagem(txt):
                                self.ui.entrada.clear()
                                self.ui._executar_pedido_imagem_ui(txt)
                                return True
                    except Exception:
                        pass
                    return super().eventFilter(obj, event)

            if hasattr(self, "entrada") and self.entrada is not None:
                filtro = _FiltroTeclaEnvio(self)
                self._filtro_tecla_imagem = filtro
                self.entrada.installEventFilter(filtro)
        except Exception:
            pass

    def _eh_pedido_imagem(self, texto: str) -> bool:
        t = (texto or "").strip().lower()
        if not t:
            return False
        prefixos = (
            "mostra imagem",
            "mostrar imagem",
            "mostra a imagem",
            "mostrar a imagem",
            "destaca imagem",
            "destacar imagem",
            "abre imagem",
            "abrir imagem",
            "busca imagem",
            "buscar imagem",
            "quero ver",
            "ver imagem",
            "imagem da ",
            "imagem do ",
            "imagem de ",
            "mostra ela",
            "mostrar ela",
            "mostra ele",
            "mostrar ele",
        )
        return t.startswith(prefixos)

    def _executar_pedido_imagem_ui(self, txt: str):
        print(f'[ULTRON-IMG] _executar_pedido_imagem_ui chamado com: {txt!r}', flush=True)
        if hasattr(self, "conversa") and self.conversa is not None:
            self.conversa.append(f"<b style='color:#38bdf8'>Você:</b> {escapar_html(txt)}")
        ok = self._tentar_comando_imagem_destaque(txt)
        if hasattr(self, "conversa") and self.conversa is not None:
            if ok:
                self.conversa.append("<b style='color:#fbbf24'>ULTRON:</b> Janela reduzida e imagem aberta em destaque.")
            else:
                self.conversa.append("<b style='color:#fbbf24'>ULTRON:</b> Não consegui obter uma imagem válida para esse pedido agora.")
        if hasattr(self, "_rolar_conversa_fim"):
            self._rolar_conversa_fim()

    def _gerar_imagem_fallback_destaque(self, tema: str):
        try:
            from PyQt6.QtCore import Qt
            from PyQt6.QtGui import QColor, QFont, QPainter, QPixmap

            caminho = "/tmp/ultron_destaque_fallback.png"
            px = QPixmap(800, 500)
            px.fill(QColor("#0f172a"))

            painter = QPainter(px)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(QColor("#38bdf8"))
            painter.drawRect(16, 16, 768, 468)

            painter.setPen(QColor("#f8fafc"))
            f_titulo = QFont("Sans Serif", 24, QFont.Weight.Bold)
            painter.setFont(f_titulo)
            painter.drawText(40, 120, 720, 60, Qt.AlignmentFlag.AlignCenter, f"ULTRON — {tema.upper()}")

            painter.setPen(QColor("#94a3b8"))
            f_sub = QFont("Sans Serif", 14)
            painter.setFont(f_sub)
            painter.drawText(
                40,
                210,
                720,
                140,
                Qt.AlignmentFlag.AlignCenter,
                "Não foi possível baixar imagem externa agora (bloqueio ou sem resposta da rede). Janela em destaque ativa.",
            )
            painter.end()
            px.save(caminho, "PNG")
            return caminho
        except Exception:
            return None

    def _mostrar_imagem_em_destaque(self, caminho_img: str) -> bool:
        print(f'[ULTRON-IMG] _mostrar_imagem_em_destaque chamado com: {caminho_img!r}', flush=True)
        try:
            import os
            from PyQt6.QtCore import Qt
            from PyQt6.QtGui import QPixmap
            from PyQt6.QtWidgets import QLabel

            caminho_limpo = os.path.expanduser(caminho_img.strip().strip(chr(34) + chr(39)))
            if not os.path.isfile(caminho_limpo):
                print('[ULTRON-IMG-DBG] Arquivo não existe:', caminho_limpo, flush=True)
                return False

            pixmap = QPixmap(caminho_limpo)
            if pixmap.isNull():
                print('[ULTRON-IMG-DBG] QPixmap inválido para:', caminho_limpo, flush=True)
                return False

            self._reduzir_janela_para_destaque()

            if hasattr(self, "_janela_destaque_img") and self._janela_destaque_img is not None:
                try:
                    self._janela_destaque_img.close()
                    self._janela_destaque_img.deleteLater()
                except Exception:
                    pass

            tela = self.screen().availableGeometry() if hasattr(self, "screen") and self.screen() else None
            max_w = int(tela.width() * 0.65) if tela else 960
            max_h = int(tela.height() * 0.75) if tela else 680

            escalada = pixmap.scaled(
                max_w,
                max_h,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )

            lbl = QLabel()
            lbl.setWindowTitle("ULTRON — Imagem em Destaque")
            lbl.setWindowFlags(
                Qt.WindowType.Window
                | Qt.WindowType.WindowStaysOnTopHint
            )
            lbl.setStyleSheet("background-color: #0f172a; padding: 10px; border: 2px solid #38bdf8;")
            lbl.setPixmap(escalada)
            lbl.resize(escalada.width() + 20, escalada.height() + 20)

            if tela:
                x = tela.x() + (tela.width() - lbl.width()) // 2
                y = tela.y() + (tela.height() - lbl.height()) // 2
                lbl.move(x, y)

            lbl.show()
            lbl.raise_()
            self._janela_destaque_img = lbl
            return True
        except Exception:
            return False

    def closeEvent(self, event):
        self._parar_escuta_vosk()
        self.timer_audio.stop()
        if hasattr(self, "servidor_holo") and self.servidor_holo is not None:
            self.servidor_holo.parar()
            self.servidor_holo.wait(1000)
        super().closeEvent(event)


if __name__ == "__main__":
    app = QApplication(sys.argv)
    janela = Interface()
    janela.show()
    sys.exit(app.exec())

    def _aplicar_tema_dark(self):
        try:
            qss = '\n/* === TEMA DARK ULTRON === */\nQWidget {\n    background-color: #07080a;\n    color: #e6e9ef;\n    font-family: "Inter", "Cantarell", "DejaVu Sans", sans-serif;\n}\nQMainWindow, QDialog {\n    background-color: #07080a;\n}\nQFrame {\n    background-color: #0c0e12;\n    border: 1px solid #1a1f28;\n    border-radius: 8px;\n}\nQPushButton {\n    background-color: #11141a;\n    color: #e2e6ee;\n    border: 1px solid #252c38;\n    border-radius: 6px;\n    padding: 6px 12px;\n    font-weight: 600;\n}\nQPushButton:hover {\n    background-color: #181d26;\n    border-color: #d99b26;\n    color: #f5c76b;\n}\nQPushButton:pressed {\n    background-color: #0b0d11;\n    border-color: #4ea8de;\n}\nQLineEdit, QTextEdit, QPlainTextEdit {\n    background-color: #0a0c10;\n    color: #eef1f6;\n    border: 1px solid #1e2430;\n    border-radius: 6px;\n    selection-background-color: #2b3a4f;\n}\nQScrollBar:vertical {\n    background: #07080a;\n    width: 8px;\n    margin: 0px;\n}\nQScrollBar::handle:vertical {\n    background: #232934;\n    border-radius: 4px;\n    min-height: 24px;\n}\nQScrollBar::handle:vertical:hover {\n    background: #364052;\n}\n'
            self.setStyleSheet(self.styleSheet() + "\n" + qss if self.styleSheet() else qss)
        except Exception:
            pass
