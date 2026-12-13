import json
import urllib.request
import subprocess
import tempfile
import os
import sys
import queue
import sounddevice as sd

from vosk import Model, KaldiRecognizer

URL = "http://localhost:11434/api/chat"
MODELO = "qwen2.5:3b"
PASTA_VOSK = "vosk-model-small-pt-0.3"

historico = [{
    "role": "system",
    "content": """
    Você é ULTRON, um assistente virtual inteligente.
    Fale sempre em português brasileiro.
    Sua personalidade é séria, confiante e tecnológica.
    Seja claro, educado e objetivo.
    """
}]

# Preparar reconhecimento de voz
print("ULTRON: Carregando reconhecimento de voz...")
modelo_voz = Model(PASTA_VOSK)
reconhecedor = KaldiRecognizer(modelo_voz, 16000)
fila_audio = queue.Queue()

def receber_audio(indata, frames, tempo, status):
    fila_audio.put(bytes(indata))

# Voz grave do ULTRON
def falar(texto):
    with tempfile.TemporaryDirectory() as pasta:
        original = os.path.join(pasta, "voz.wav")
        final = os.path.join(pasta, "ultron.wav")

        subprocess.run([
            sys.executable, "-m", "piper",
            "-m", "pt_BR-jeff-medium",
            "--length_scale", "1.12",
            "-f", original,
            "--", texto
        ], check=True)

        subprocess.run([
            "ffmpeg", "-y", "-i", original,
            "-af", "asetrate=22050*0.89,aresample=22050,atempo=1.124",
            final
        ], stdout=subprocess.DEVNULL,
           stderr=subprocess.DEVNULL,
           check=True)

        subprocess.run([
            "ffplay", "-autoexit", "-nodisp", final
        ], stdout=subprocess.DEVNULL,
           stderr=subprocess.DEVNULL)

# Inteligência artificial
def perguntar(pergunta):
    historico.append({
        "role": "user",
        "content": pergunta
    })

    dados = json.dumps({
        "model": MODELO,
        "messages": historico,
        "stream": False
    }).encode("utf-8")

    requisicao = urllib.request.Request(
        URL,
        data=dados,
        headers={"Content-Type": "application/json"}
    )

    with urllib.request.urlopen(requisicao, timeout=180) as resposta:
        resultado = json.loads(resposta.read())

    resposta_ultron = resultado["message"]["content"]

    historico.append({
        "role": "assistant",
        "content": resposta_ultron
    })

    print("\nULTRON:", resposta_ultron, "\n")
    falar(resposta_ultron)

# Microfone
def ouvir():
    global reconhecedor

    reconhecedor.Reset()

    while not fila_audio.empty():
        fila_audio.get_nowait()

    print("\nULTRON: Estou ouvindo. Pode falar...")

    with sd.RawInputStream(
        samplerate=16000,
        blocksize=8000,
        dtype="int16",
        channels=1,
        callback=receber_audio
    ):
        while True:
            dados = fila_audio.get()

            if reconhecedor.AcceptWaveform(dados):
                resultado = json.loads(reconhecedor.Result())
                texto = resultado.get("text", "")

                if texto:
                    print("VOCÊ:", texto)
                    return texto

print("\n================================")
print("          ULTRON ONLINE")
print("================================")
print("1 - Conversar digitando")
print("2 - Conversar pelo microfone")
print("3 - Encerrar")
print("================================")

while True:
    try:
        modo = input("\nESCOLHA O MODO: ").strip()

        if modo == "3":
            print("\nULTRON: Encerrando sistemas.")
            falar("Encerrando sistemas. Até logo.")
            break

        elif modo == "1":
            pergunta = input("\nVOCÊ: ").strip()

        elif modo == "2":
            pergunta = ouvir()

        else:
            print("ULTRON: Opção inválida.")
            continue

        if pergunta.lower() in ["sair", "encerrar", "desligar"]:
            print("\nULTRON: Encerrando sistemas.")
            falar("Até logo. Sistemas em espera.")
            break

        if pergunta:
            perguntar(pergunta)

    except KeyboardInterrupt:
        print("\nULTRON: Sistemas encerrados.")
        break

    except Exception as erro:
        print("\nULTRON: Erro:", erro)
