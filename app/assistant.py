#!/usr/bin/env python3
"""Offline Hindi floor-request listener for Raspberry Pi Zero 2 W.

Use only with a manufacturer-approved isolated dry-contact interface.
This prototype is not a certified lift controller.
"""
import json
import logging
import subprocess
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

def speak(text):
    try:
        subprocess.run(["espeak-ng", "-v", "hi", text], check=False, timeout=10)
    except Exception:
        log.exception("TTS failed")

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
    output_device = CONFIG.get("output_device")
    wake_phrases = CONFIG.get("wake_phrases", ["राधे राधे"])
    command_deadline = 0
    log.info("Assistant ready. Wake phrase: %s", ", ".join(wake_phrases))

    try:
        with sd.RawInputStream(samplerate=rate, blocksize=8000, device=input_device,
                               dtype="int16", channels=int(CONFIG.get("channels", 1))) as stream:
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
                    speak("जी, बताइए कौन से फ्लोर पर जाना है")
                    continue
                if now <= command_deadline:
                    floor = identify_floor(text)
                    command_deadline = 0
                    if floor is None:
                        speak("माफ़ कीजिए, फ्लोर समझ नहीं आया")
                        continue
                    speak(FLOOR_NAMES[floor] + " के लिए अनुरोध भेज रहा हूँ")
                    device = gpio[floor]
                    device.on()
                    time.sleep(max(0.1, int(CONFIG.get("pulse_ms", 500)) / 1000.0))
                    device.off()
                    log.info("Issued %s pulse on BCM GPIO %s", floor, CONFIG["gpio_by_floor"][floor])
                elif text:
                    log.debug("Ignoring speech without wake phrase")
    finally:
        for device in gpio.values():
            device.off()
            device.close()

if __name__ == "__main__":
    main()
