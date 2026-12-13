import sounddevice as sd
import queue
import json
from vosk import Model, KaldiRecognizer

modelo = Model("vosk-model-small-pt-0.3")
reconhecedor = KaldiRecognizer(modelo, 16000)
fila = queue.Queue()

def receber_audio(indata, frames, tempo, status):
    fila.put(bytes(indata))

print("ULTRON: Inicializando microfone...")
print("ULTRON: Pode falar. Diga alguma coisa!\n")

with sd.RawInputStream(
    samplerate=16000,
    blocksize=8000,
    dtype="int16",
    channels=1,
    callback=receber_audio
):
    while True:
        dados = fila.get()

        if reconhecedor.AcceptWaveform(dados):
            resultado = json.loads(reconhecedor.Result())
            texto = resultado.get("text", "")

            if texto:
                print("VOCÊ:", texto)

