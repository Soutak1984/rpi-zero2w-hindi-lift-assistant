#!/usr/bin/env python3
"""Offline Hindi floor-request listener for Raspberry Pi Zero 2 W.

Use only with a manufacturer-approved isolated dry-contact interface.
This prototype is not a certified lift controller.
"""
import json
import logging
import queue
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


def speak(text, input_stream=None, audio_queue=None, recognizer=None):
    """Pause capture, play one announcement, then resume with a clean queue."""
    stopped = False
    wav_path = None
    try:
        if input_stream is not None:
            input_stream.stop()
            stopped = True
            if audio_queue is not None:
                while True:
                    try:
                        audio_queue.get_nowait()
                    except queue.Empty:
                        break

        if not Path(PIPER_BIN).exists() and shutil.which(PIPER_BIN) is None:
            raise FileNotFoundError(f"Piper executable not found: {PIPER_BIN}")
        if not PIPER_MODEL.is_file():
            raise FileNotFoundError(f"Piper Hindi voice model not found: {PIPER_MODEL}")

        with tempfile.NamedTemporaryFile(prefix="lift-tts-", suffix=".wav", delete=False) as wav:
            wav_path = wav.name
        subprocess.run(
            [PIPER_BIN, "--model", str(PIPER_MODEL), "--output_file", wav_path],
            input=text + "\n", text=True, check=True,
            timeout=int(CONFIG.get("tts_timeout_seconds", 45)),
            stdout=subprocess.DEVNULL,
        )
        subprocess.run(
            ["aplay", "-q", "-D", ALSA_OUTPUT, wav_path],
            check=True, timeout=int(CONFIG.get("playback_timeout_seconds", 30)),
        )
    except Exception:
        log.exception("Hindi TTS playback failed")
    finally:
        if wav_path:
            Path(wav_path).unlink(missing_ok=True)
        if stopped:
            try:
                if recognizer is not None:
                    recognizer.Reset()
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

    rate = int(CONFIG.get("sample_rate", 16000))
    channels = int(CONFIG.get("channels", 1))
    input_device = CONFIG.get("input_device")
    model = Model(CONFIG["model_path"])

    # Restrict decoding to the phrases this appliance actually needs.
    grammar_phrases = list(CONFIG.get("wake_phrases", ["राधे राधे"]))
    for aliases in FLOOR_ALIASES.values():
        grammar_phrases.extend(aliases)
    grammar = json.dumps(grammar_phrases + ["[unk]"], ensure_ascii=False)
    recognizer = KaldiRecognizer(model, rate, grammar)
    recognizer.SetWords(False)

    audio_queue = queue.Queue(maxsize=16)  # up to 4 seconds at 250 ms per block
    callback_stats = {"dropped": 0, "device_overflows": 0}
    last_stats_log = time.monotonic()
    command_deadline = 0
    wake_phrases = CONFIG.get("wake_phrases", ["राधे राधे"])

    def audio_callback(indata, frames, time_info, status):
        if status:
            callback_stats["device_overflows"] += 1
        try:
            audio_queue.put_nowait(bytes(indata))
        except queue.Full:
            callback_stats["dropped"] += 1

    log.info("Assistant ready. Wake phrase: %s", ", ".join(wake_phrases))
    log.info("Microphone input device: %s at %s Hz; callback capture enabled", input_device, rate)
    log.info("Hindi command grammar enabled; queue capacity: 4 seconds")
    log.info("Hindi TTS voice: Priyamvada (hi_IN), ALSA output: %s", ALSA_OUTPUT)

    try:
        with sd.RawInputStream(
            samplerate=rate,
            blocksize=4000,
            device=input_device,
            dtype="int16",
            channels=channels,
            callback=audio_callback,
        ) as stream:
            while True:
                try:
                    data = audio_queue.get(timeout=1.0)
                except queue.Empty:
                    continue

                if recognizer.AcceptWaveform(data):
                    result = json.loads(recognizer.Result())
                    text = result.get("text", "").strip()
                    if text:
                        log.info("Recognized: %s", text)
                        now = time.monotonic()
                        normalized = text.replace(" ", "")
                        wake_found = any(p.replace(" ", "") in normalized for p in wake_phrases)
                        if wake_found:
                            command_deadline = now + int(CONFIG.get("command_window_seconds", 8))
                            log.info("Wake phrase detected (final); starting response")
                            speak(
                                "जी, बताइए कौन से फ्लोर पर जाना है",
                                stream, audio_queue, recognizer,
                            )
                            continue

                        if now <= command_deadline:
                            floor = identify_floor(text)
                            command_deadline = 0
                            if floor is None:
                                speak("माफ़ कीजिए, फ्लोर समझ नहीं आया", stream, audio_queue, recognizer)
                                continue

                            speak(
                                FLOOR_NAMES[floor] + " के लिए अनुरोध भेज रही हूँ",
                                stream, audio_queue, recognizer,
                            )
                            device = gpio[floor]
                            device.on()
                            time.sleep(max(0.1, int(CONFIG.get("pulse_ms", 500)) / 1000.0))
                            device.off()
                            log.info("Issued %s pulse on BCM GPIO %s", floor, CONFIG["gpio_by_floor"][floor])
                        else:
                            log.debug("Ignoring speech without wake phrase")
                else:
                    # Vosk partials can identify the wake phrase before its
                    # silence-based final endpoint. Trigger only once per utterance.
                    partial = json.loads(recognizer.PartialResult()).get("partial", "").strip()
                    if partial:
                        normalized = partial.replace(" ", "")
                        wake_found = any(p.replace(" ", "") in normalized for p in wake_phrases)
                        if wake_found:
                            now = time.monotonic()
                            command_deadline = now + int(CONFIG.get("command_window_seconds", 8))
                            log.info("Wake phrase detected (partial): %s", partial)
                            speak(
                                "जी, बताइए कौन से फ्लोर पर जाना है",
                                stream, audio_queue, recognizer,
                            )
                            continue

                now = time.monotonic()
                if now - last_stats_log >= 10:
                    if callback_stats["dropped"] or callback_stats["device_overflows"]:
                        log.warning(
                            "Audio stats: dropped_blocks=%d device_overflows=%d",
                            callback_stats["dropped"], callback_stats["device_overflows"],
                        )
                    last_stats_log = now
    finally:
        for device in gpio.values():
            device.off()
            device.close()


if __name__ == "__main__":
    main()
