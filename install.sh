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
  espeak-ng unzip wget ca-certificates

install -d -m 0755 /opt/hindi-lift-assistant/models
install -m 0644 config.json /opt/hindi-lift-assistant/config.json
install -m 0755 app/assistant.py /opt/hindi-lift-assistant/assistant.py

MODEL_DIR="/opt/hindi-lift-assistant/models/vosk-model-small-hi-0.22"
MODEL_ZIP="/tmp/vosk-model-small-hi-0.22.zip"
if [[ ! -d "$MODEL_DIR" ]]; then
  wget -O "$MODEL_ZIP" "https://alphacephei.com/vosk/models/vosk-model-small-hi-0.22.zip"
  unzip -q "$MODEL_ZIP" -d /opt/hindi-lift-assistant/models
  rm -f "$MODEL_ZIP"
fi

python3 -m venv --system-site-packages /opt/hindi-lift-assistant/venv
/opt/hindi-lift-assistant/venv/bin/pip install --no-cache-dir vosk sounddevice gpiozero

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
echo "Installed. Do not connect to lift equipment until isolated outputs are bench-tested and approved by a qualified lift professional."
echo "Start with: systemctl start hindi-lift-assistant"
