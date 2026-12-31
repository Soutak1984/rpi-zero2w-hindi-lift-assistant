#!/usr/bin/env bash
set -euo pipefail
if [[ $EUID -ne 0 ]]; then echo "Run with sudo: sudo ./install.sh" >&2; exit 1; fi

ARCH="$(dpkg --print-architecture)"
if [[ "$ARCH" != "armhf" && "$ARCH" != "arm64" ]]; then
  echo "Warning: expected Raspberry Pi OS armhf/arm64; detected $ARCH"
fi

apt-get update
DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
  python3 python3-venv python3-pip python3-dev \
  portaudio19-dev libasound2-dev alsa-utils \
  unzip wget ca-certificates

BASE="/opt/hindi-lift-assistant"
install -d -m 0755 "$BASE/models" "$BASE/voices"
install -m 0644 config.json "$BASE/config.json"
install -m 0755 app/assistant.py "$BASE/assistant.py"

VOSK_DIR="$BASE/models/vosk-model-small-hi-0.22"
VOSK_ZIP="/tmp/vosk-model-small-hi-0.22.zip"
if [[ ! -d "$VOSK_DIR" ]]; then
  wget --tries=3 -O "$VOSK_ZIP" "https://alphacephei.com/vosk/models/vosk-model-small-hi-0.22.zip"
  unzip -q "$VOSK_ZIP" -d "$BASE/models"
  rm -f "$VOSK_ZIP"
fi

python3 -m venv --system-site-packages "$BASE/venv"
"$BASE/venv/bin/pip" install --no-cache-dir --upgrade pip
"$BASE/venv/bin/pip" install --no-cache-dir vosk sounddevice gpiozero piper-tts

# Indian Hindi female neural voice: Piper hi_IN-priyamvada-medium.
VOICE_BASE="https://huggingface.co/rhasspy/piper-voices/resolve/main/hi/hi_IN/priyamvada/medium"
VOICE="$BASE/voices/hi_IN-priyamvada-medium"
if [[ ! -s "$VOICE.onnx" ]]; then
  wget --tries=3 --timeout=30 -L -O "$VOICE.onnx" "$VOICE_BASE/hi_IN-priyamvada-medium.onnx"
fi
if [[ ! -s "$VOICE.onnx.json" ]]; then
  wget --tries=3 --timeout=30 -L -O "$VOICE.onnx.json" "$VOICE_BASE/hi_IN-priyamvada-medium.onnx.json"
fi

test -s "$VOICE.onnx"
test -s "$VOICE.onnx.json"
"$BASE/venv/bin/piper" --help >/dev/null

cat >/etc/systemd/system/hindi-lift-assistant.service <<'UNIT'
[Unit]
Description=Offline Hindi Voice Lift Assistant (prototype)
After=sound.target
Wants=sound.target

[Service]
Type=simple
User=root
WorkingDirectory=/opt/hindi-lift-assistant
ExecStart=/opt/hindi-lift-assistant/venv/bin/python /opt/hindi-lift-assistant/assistant.py
Restart=on-failure
RestartSec=5
Environment=PYTHONUNBUFFERED=1

[Install]
WantedBy=multi-user.target
UNIT

systemctl daemon-reload
systemctl enable hindi-lift-assistant.service
echo "Installed. Hindi voice: Priyamvada (India, female)."
echo "Start with: systemctl start hindi-lift-assistant"
echo "Do not connect lift outputs until isolated outputs are bench-tested and approved by a qualified lift professional."
