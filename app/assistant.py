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
    "ground": "ग्राउंड फ्लोर", "first": "पहला फ्लोर",
    "second": "दूसरा फ्लोर", "third": "तीसरा फ्लोर",
    "fourth": "चौथा फ्लोर",
}
PROMPTS = {
    "ask": "जी, बताइए कौन से फ्लोर पर जाना है",
    "unknown": "माफ़ कीजिए, फ्लोर समझ नहीं आया",
    **{f"confirm_{floor}": name + " के लिए अनुरोध भेज रही हूँ"
       for floor, name in FLOOR_NAMES.items()},
}

PIPER_MODEL = Path(CONFIG.get(
    "tts_model_path", "/opt/hindi-lift-assistant/voices/hi_IN-priyamvada-medium.onnx"
))
PIPER_BIN = CONFIG.get("piper_executable", "/opt/hindi-lift-assistant/venv/bin/piper")
ALSA_OUTPUT = CONFIG.get("output_alsa_device", "plughw:0,0")


def prepare_prompts():
    """Synthesize all fixed prompts once, before listening starts."""
    if not Path(PIPER_BIN).exists() and shutil.which(PIPER_BIN) is None:
        raise FileNotFoundError(f"Piper executable not found: {PIPER_BIN}")
    if not PIPER_MODEL.is_file():
        raise FileNotFoundError(f"Piper Hindi voice model not found: {PIPER_MODEL}")
    prompt_dir = Path(tempfile.mkdtemp(prefix="hindi-lift-prompts-"))
    cache = {}
    try:
        for key, phrase in PROMPTS.items():
            wav_path = prompt_dir / f"{key}.wav"
            subprocess.run(
                [PIPER_BIN, "--model", str(PIPER_MODEL), "--output_file", str(wav_path)],
                input=phrase + "\n", text=True, check=True,
                timeout=int(CONFIG.get("tts_timeout_seconds", 45)),
                stdout=subprocess.DEVNULL,
            )
            cache[key] = wav_path
            log.info("Prepared voice prompt: %s", key)
    except Exception:
        shutil.rmtree(prompt_dir, ignore_errors=True)
        raise
    return prompt_dir, cache


def speak(prompt_key, prompt_cache, input_stream, audio_queue, recognizer):
    """Play cached speech; resume capture with a fresh recognizer and queue."""
    stopped = False
    started = time.monotonic()
    try:
        input_stream.stop()
        stopped = True
        while True:
            try:
                audio_queue.get_nowait()
            except queue.Empty:
                break
        subprocess.run(
            ["aplay", "-q", "-D", ALSA_OUTPUT, str(prompt_cache[prompt_key])],
            check=True, timeout=int(CONFIG.get("playback_timeout_seconds", 30)),
        )
        log.info("Prompt playback completed: %s (%.2fs)", prompt_key, time.monotonic() - started)
        return True
    except Exception:
        log.exception("Hindi TTS playback failed for prompt: %s", prompt_key)
        return False
    finally:
        if stopped:
            try:
                while True:
                    try:
                        audio_queue.get_nowait()
                    except queue.Empty:
                        break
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
    prompt_dir = None
    active_low = bool(CONFIG.get("active_low", True))
    try:
        for floor, pin in CONFIG["gpio_by_floor"].items():
            gpio[floor] = OutputDevice(int(pin), active_high=not active_low, initial_value=False)

        rate = int(CONFIG.get("sample_rate", 16000))
        channels = int(CONFIG.get("channels", 1))
        input_device = CONFIG.get("input_device")
        model = Model(CONFIG["model_path"])

        grammar_phrases = list(CONFIG.get("wake_phrases", ["राधे राधे"]))
        for aliases in FLOOR_ALIASES.values():
            grammar_phrases.extend(aliases)
        grammar = json.dumps(grammar_phrases + ["[unk]"], ensure_ascii=False)
        recognizer = KaldiRecognizer(model, rate, grammar)
        recognizer.SetWords(False)

        audio_queue = queue.Queue(maxsize=16)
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

        log.info("Preparing cached Hindi voice prompts...")
        prompt_dir, prompt_cache = prepare_prompts()
        log.info("All Hindi voice prompts ready.")
        log.info("Assistant ready. Wake phrase: %s", ", ".join(wake_phrases))
        log.info("Microphone input device: %s at %s Hz; callback capture enabled", input_device, rate)
        log.info("Hindi command grammar enabled; queue capacity: 4 seconds")
        log.info("Hindi TTS voice: Priyamvada (hi_IN), ALSA output: %s", ALSA_OUTPUT)

        with sd.RawInputStream(
            samplerate=rate, blocksize=4000, device=input_device,
            dtype="int16", channels=channels, callback=audio_callback,
        ) as stream:
            while True:
                try:
                    data = audio_queue.get(timeout=1.0)
                except queue.Empty:
                    continue

                if recognizer.AcceptWaveform(data):
                    text = json.loads(recognizer.Result()).get("text", "").strip()
                    if text:
                        log.info("Recognized: %s", text)
                        now = time.monotonic()
                        normalized = text.replace(" ", "")
                        wake_found = any(p.replace(" ", "") in normalized for p in wake_phrases)
                        if wake_found:
                            log.info("Wake phrase detected (final); playing prompt")
                            speak("ask", prompt_cache, stream, audio_queue, recognizer)
                            # Start the command timer AFTER the spoken prompt and mic restart.
                            command_deadline = time.monotonic() + int(CONFIG.get("command_window_seconds", 8))
                            log.info("Floor command window opened for %s seconds",
                                     int(CONFIG.get("command_window_seconds", 8)))
                            continue

                        if now <= command_deadline:
                            floor = identify_floor(text)
                            command_deadline = 0
                            if floor is None:
                                speak("unknown", prompt_cache, stream, audio_queue, recognizer)
                                continue
                            speak(f"confirm_{floor}", prompt_cache, stream, audio_queue, recognizer)
                            device = gpio[floor]
                            device.on()
                            time.sleep(max(0.1, int(CONFIG.get("pulse_ms", 500)) / 1000.0))
                            device.off()
                            log.info("Issued %s pulse on BCM GPIO %s", floor, CONFIG["gpio_by_floor"][floor])
                        else:
                            log.debug("Ignoring speech without wake phrase")
                else:
                    partial = json.loads(recognizer.PartialResult()).get("partial", "").strip()
                    if partial:
                        normalized = partial.replace(" ", "")
                        wake_found = any(p.replace(" ", "") in normalized for p in wake_phrases)
                        if wake_found:
                            log.info("Wake phrase detected (partial): %s", partial)
                            speak("ask", prompt_cache, stream, audio_queue, recognizer)
                            command_deadline = time.monotonic() + int(CONFIG.get("command_window_seconds", 8))
                            log.info("Floor command window opened for %s seconds",
                                     int(CONFIG.get("command_window_seconds", 8)))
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
        if prompt_dir is not None:
            shutil.rmtree(prompt_dir, ignore_errors=True)


if __name__ == "__main__":
    main()
