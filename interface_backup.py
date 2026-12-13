import sys
import json
import math
import urllib.request

from PyQt6.QtWidgets import *
from PyQt6.QtCore import *
from PyQt6.QtGui import *


URL = "http://localhost:11434/api/chat"
MODELO = "qwen2.5:3b"


class Inteligencia(QThread):
    resposta = pyqtSignal(str)

    def __init__(self, mensagens):
        super().__init__()
        self.mensagens = mensagens

    def run(self):
        try:
            dados = json.dumps({
                "model": MODELO,
                "messages": self.mensagens,
                "stream": False
            }).encode("utf-8")

            req = urllib.request.Request(
                URL, data=dados,
                headers={"Content-Type": "application/json"}
            )

            with urllib.request.urlopen(req, timeout=180) as r:
                resultado = json.loads(r.read())

            self.resposta.emit(resultado["message"]["content"])

        except Exception as erro:
            self.resposta.emit("Não consegui acessar meu núcleo de inteligência: " + str(erro))


class Esfera(QWidget):
    def __init__(self):
        super().__init__()
        self.angulo = 0
        self.estado = "REPOUSO"
        self.pulso = 0

        self.timer = QTimer(self)
        self.timer.timeout.connect(self.animar)
        self.timer.start(30)

        self.setMinimumHeight(300)

    def animar(self):
        self.angulo += 2
        self.pulso += 0.12
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)

        w, h = self.width(), self.height()
        cx, cy = w / 2, h / 2

        p.fillRect(self.rect(), QColor("#080b12"))

        intensidade = 1 + 0.08 * math.sin(self.pulso * 2)

        if self.estado == "FALANDO":
            intensidade = 1.18 + 0.15 * math.sin(self.pulso * 5)
        elif self.estado == "PENSANDO":
            intensidade = 1 + 0.12 * math.sin(self.pulso * 3)

        raio = min(w, h) * 0.25 * intensidade

        # Anéis orbitais
        p.save()
        p.translate(cx, cy)
        p.rotate(self.angulo)

        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor("#8b2020"), 2))
        p.drawEllipse(int(-raio*1.5), int(-raio*0.45),
                      int(raio*3), int(raio*0.9))

        p.rotate(65)
        p.setPen(QPen(QColor("#e13b3b"), 2))
        p.drawEllipse(int(-raio*1.45), int(-raio*0.5),
                      int(raio*2.9), int(raio))

        p.restore()

        # Brilho externo
        brilho = QRadialGradient(cx, cy, raio * 1.5)
        brilho.setColorAt(0, QColor(255, 30, 30, 70))
        brilho.setColorAt(1, QColor(255, 0, 0, 0))

        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(brilho)
        p.drawEllipse(QPointF(cx, cy), raio*1.5, raio*1.5)

        # Esfera metálica
        grad = QRadialGradient(cx-raio*0.35, cy-raio*0.4, raio*1.8)
        grad.setColorAt(0, QColor("#e2e8ed"))
        grad.setColorAt(0.35, QColor("#64717d"))
        grad.setColorAt(0.75, QColor("#202a35"))
        grad.setColorAt(1, QColor("#090d14"))

        p.setBrush(grad)
        p.setPen(QPen(QColor("#bdc7d0"), 2))
        p.drawEllipse(QPointF(cx, cy), raio, raio)

        # Núcleo vermelho
        nucleo = QRadialGradient(cx, cy, raio*0.7)
        nucleo.setColorAt(0, QColor("#ffb0b0"))
        nucleo.setColorAt(0.3, QColor("#ff2020"))
        nucleo.setColorAt(1, QColor(130, 0, 0, 0))

        p.setBrush(nucleo)
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(QPointF(cx, cy), raio*0.65, raio*0.65)

        # Partículas orbitais
        for i in range(8):
            a = math.radians(self.angulo * 2 + i * 45)
            x = cx + math.cos(a) * raio * 1.25
            y = cy + math.sin(a) * raio * 0.65

            p.setBrush(QColor("#ff5555"))
            p.drawEllipse(QPointF(x, y), 3, 3)


class Interface(QWidget):
    def __init__(self):
        super().__init__()

        self.setWindowTitle("ULTRON | Núcleo de Inteligência")
        self.resize(1050, 720)
        self.setMinimumSize(750, 550)

        self.mensagens = [{
            "role": "system",
            "content": (
                "Você é ULTRON, um assistente virtual inteligente. "
                "Fale em português brasileiro. "
                "Sua personalidade é séria, confiante e tecnológica."
            )
        }]

        self.setStyleSheet("""
            QWidget {
                background: #080b12;
                color: #e4e8ed;
                font-family: Arial;
            }
            QPushButton {
                background: #252d38;
                border: 1px solid #a92727;
                border-radius: 8px;
                padding: 12px;
                color: white;
            }
            QPushButton:hover {
                background: #641818;
            }
            QLineEdit {
                background: #151c25;
                border: 1px solid #a92727;
                border-radius: 8px;
                padding: 12px;
                color: white;
            }
            QTextEdit {
                background: #101720;
                border: 1px solid #303b48;
                border-radius: 8px;
                padding: 8px;
                color: white;
            }
        """)

        principal = QHBoxLayout(self)

        esquerda = QVBoxLayout()
        titulo = QLabel("U L T R O N")
        titulo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        titulo.setStyleSheet("font-size: 27px; color: #ff3333; font-weight: bold;")
        esquerda.addWidget(titulo)

        self.esfera = Esfera()
        esquerda.addWidget(self.esfera, 1)

        self.status = QLabel("● NÚCLEO EM REPOUSO")
        self.status.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.status.setStyleSheet("color: #ff4444; font-size: 14px;")
        esquerda.addWidget(self.status)

        principal.addLayout(esquerda, 3)

        direita = QVBoxLayout()

        historico_titulo = QLabel("HISTÓRICO DE CONVERSAS")
        historico_titulo.setStyleSheet("color: #ff4444; font-weight: bold;")
        direita.addWidget(historico_titulo)

        self.conversa = QTextEdit()
        self.conversa.setReadOnly(True)
        self.conversa.setPlaceholderText("Suas conversas aparecerão aqui...")
        direita.addWidget(self.conversa, 1)

        self.entrada = QLineEdit()
        self.entrada.setPlaceholderText("Digite uma mensagem...")
        self.entrada.returnPressed.connect(self.enviar)
        direita.addWidget(self.entrada)

        botao = QPushButton("ENVIAR COMANDO")
        botao.clicked.connect(self.enviar)
        direita.addWidget(botao)

        principal.addLayout(direita, 2)

    def enviar(self):
        texto = self.entrada.text().strip()

        if not texto:
            return

        self.entrada.clear()
        self.conversa.append("<b style='color:#64b5ff'>VOCÊ:</b> " + texto)

        self.mensagens.append({
            "role": "user",
            "content": texto
        })

        self.status.setText("● PROCESSANDO")
        self.esfera.estado = "PENSANDO"

        self.botao_trabalho = Inteligencia(self.mensagens.copy())
        self.botao_trabalho.resposta.connect(self.receber)
        self.botao_trabalho.start()

    def receber(self, texto):
        self.mensagens.append({
            "role": "assistant",
            "content": texto
        })

        seguro = texto.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        seguro = seguro.replace("\n", "<br>")

        self.conversa.append(
            "<b style='color:#ff5555'>ULTRON:</b> " + seguro
        )

        self.status.setText("● RESPOSTA CONCLUÍDA")
        self.esfera.estado = "FALANDO"


app = QApplication(sys.argv)
janela = Interface()
janela.show()
sys.exit(app.exec())
