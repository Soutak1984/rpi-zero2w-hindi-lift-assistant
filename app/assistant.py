#!/usr/bin/env python3
"""Offline Hindi floor-request listener for Raspberry Pi Zero 2 W.

Use only with a manufacturer-approved isolated dry-contact interface.
This prototype is not a certified lift controller.
"""
import json
import logging
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

import sounddevice as sd
from vosk import Model, KaldiRecognizer
from gpiozero import OutputDevice

BASE = Path("/opt/hindi-lift-assistant")
CONFIG = json.loads((BASE / "config.json").read_text(encoding="utf-8"))
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("hindi-lift")

FLOOR_ALIASES = {
    "ground": ["ग्राउंड", "जीरो", "ज़ीरो", "भूतल", "नीचे वाला फ्लोर"],
    "first": ["पहला", "फर्स्ट", "एक नंबर", "एक नम्बर"],
    "second": ["दूसरा", "सेकंड", "दो नंबर", "दो नम्बर"],
    "third": ["तीसरा", "थर्ड", "तीन नंबर", "तीन नम्बर"],
    "fourth": ["चौथा", "फोर्थ", "चार नंबर", "चार नम्बर"],
}
FLOOR_NAMES = {
    "ground": "ग्राउंड फ्लोर",
    "first": "पहला फ्लोर",
    "second": "दूसरा फ्लोर",
    "third": "तीसरा फ्लोर",
    "fourth": "चौथा फ्लोर",
}

PIPER_MODEL = Path(CONFIG.get(
    "tts_model_path",
    "/opt/hindi-lift-assistant/voices/hi_IN-priyamvada-medium.onnx",
))
PIPER_BIN = CONFIG.get("piper_executable", "/opt/hindi-lift-assistant/venv/bin/piper")
ALSA_OUTPUT = CONFIG.get("output_alsa_device", "plughw:0,0")


def speak(text, input_stream=None):
    """Speak one complete announcement through the selected USB DAC.

    Pause capture during playback so the microphone does not feed the
    assistant's own announcement back into Vosk.
    """
    stopped = False
    wav_path = None
    try:
        if input_stream is not None:
            input_stream.stop()
            stopped = True

        if not Path(PIPER_BIN).exists() and shutil.which(PIPER_BIN) is None:
            raise FileNotFoundError(f"Piper executable not found: {PIPER_BIN}")
        if not PIPER_MODEL.is_file():
            raise FileNotFoundError(f"Piper Hindi voice model not found: {PIPER_MODEL}")

        with tempfile.NamedTemporaryFile(prefix="lift-tts-", suffix=".wav", delete=False) as wav:
            wav_path = wav.name

        # Piper creates a complete WAV first; aplay starts only after synthesis
        # finishes. This avoids truncated/overlapping chunks on the USB DAC.
        subprocess.run(
            [PIPER_BIN, "--model", str(PIPER_MODEL), "--output_file", wav_path],
            input=text + "\n",
            text=True,
            check=True,
            timeout=int(CONFIG.get("tts_timeout_seconds", 45)),
            stdout=subprocess.DEVNULL,
        )
        subprocess.run(
            ["aplay", "-q", "-D", ALSA_OUTPUT, wav_path],
            check=True,
            timeout=int(CONFIG.get("playback_timeout_seconds", 30)),
        )
    except Exception:
        log.exception("Hindi TTS playback failed")
    finally:
        if wav_path:
            Path(wav_path).unlink(missing_ok=True)
        if stopped:
            try:
                input_stream.start()
            except Exception:
                log.exception("Could not restart microphone capture")


def identify_floor(text):
    text = text.lower()
    for floor, aliases in FLOOR_ALIASES.items():
        if any(alias in text for alias in aliases):
            return floor
    return None


def main():
    gpio = {}
    active_low = bool(CONFIG.get("active_low", True))
    for floor, pin in CONFIG["gpio_by_floor"].items():
        gpio[floor] = OutputDevice(int(pin), active_high=not active_low, initial_value=False)

    model = Model(CONFIG["model_path"])
    rate = int(CONFIG.get("sample_rate", 16000))
    recognizer = KaldiRecognizer(model, rate)
    input_device = CONFIG.get("input_device")
    wake_phrases = CONFIG.get("wake_phrases", ["राधे राधे"])
    command_deadline = 0
    log.info("Assistant ready. Wake phrase: %s", ", ".join(wake_phrases))
    log.info("Hindi TTS voice: Priyamvada (hi_IN), ALSA output: %s", ALSA_OUTPUT)

    try:
        with sd.RawInputStream(
            samplerate=rate,
            blocksize=8000,
            device=input_device,
            dtype="int16",
            channels=int(CONFIG.get("channels", 1)),
        ) as stream:
            while True:
                data, overflowed = stream.read(4000)
                if overflowed:
                    log.warning("Audio input overflow")
                if not recognizer.AcceptWaveform(bytes(data)):
                    continue
                result = json.loads(recognizer.Result())
                text = result.get("text", "").strip()
                if not text:
                    continue
                log.info("Recognized: %s", text)
                now = time.monotonic()
                if any(phrase in text for phrase in wake_phrases):
                    command_deadline = now + int(CONFIG.get("command_window_seconds", 8))
                    speak("जी, बताइए कौन से फ्लोर पर जाना है", stream)
                    continue
                if now <= command_deadline:
                    floor = identify_floor(text)
                    command_deadline = 0
                    if floor is None:
                        speak("माफ़ कीजिए, फ्लोर समझ नहीं आया", stream)
                        continue
                    speak(FLOOR_NAMES[floor] + " के लिए अनुरोध भेज रही हूँ", stream)
                    device = gpio[floor]
                    device.on()
                    time.sleep(max(0.1, int(CONFIG.get("pulse_ms", 500)) / 1000.0))
                    device.off()
                    log.info("Issued %s pulse on BCM GPIO %s", floor, CONFIG["gpio_by_floor"][floor])
                else:
                    log.debug("Ignoring speech without wake phrase")
    finally:
        for device in gpio.values():
            device.off()
            device.close()


if __name__ == "__main__":
    main()
