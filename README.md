# Raspberry Pi Zero 2 W — Offline Hindi Voice Lift Assistant

Starter software for a five-stop lift request interface using fixed Hindi voice commands.

## Hardware target
- Raspberry Pi Zero 2 W with Raspberry Pi OS Lite (32-bit recommended)
- USB microphone and USB speaker through a powered OTG hub
- Five-channel **galvanically isolated** dry-contact interface
- Five floor outputs: BCM GPIO 5, 6, 12, 13, 16

## Voice flow
Wake phrase: **राधे राधे**. After the wake phrase, the assistant listens for a fixed floor command (Ground through Fourth), speaks a short confirmation and issues a configurable pulse.

Speech recognition uses the Vosk Hindi small model. The wake phrase is recognized by the same speech recognizer; this is not a dedicated wake-word engine. After initial model installation, recognition is intended to work offline.

## Install
On Raspberry Pi OS Lite, connect to the internet for the first setup:

```bash
sudo apt update
sudo apt install -y git
git clone https://github.com/Soutak1984/rpi-zero2w-hindi-lift-assistant.git
cd rpi-zero2w-hindi-lift-assistant
chmod +x install.sh
sudo ./install.sh
```

Then inspect the service:

```bash
sudo systemctl status hindi-lift-assistant --no-pager
sudo journalctl -u hindi-lift-assistant -f
```

Audio devices can be checked with `arecord -l` and `aplay -l`. Edit `config.json` before installation to change audio device indices, pulse duration, wake phrases or GPIO mapping.

## GPIO mapping (BCM numbering)
| Floor | BCM GPIO | Physical pin |
|---|---:|---:|
| Ground | 5 | 29 |
| First | 6 | 31 |
| Second | 12 | 32 |
| Third | 13 | 33 |
| Fourth | 16 | 36 |

## Safety — mandatory
This is a prototype voice-request interface, **not a certified lift controller or safety device**. Never connect Raspberry Pi GPIO directly to lift terminals. Use only documented low-voltage call inputs through an appropriately rated, galvanically isolated interface approved by the lift-controller manufacturer and lift contractor. Do not modify or connect to door interlocks, brakes, motor controls, emergency circuits or any safety chain. Verify output polarity and pulse behavior on a bench, then have a qualified lift professional commission it. The software's spoken confirmation only means a command was recognized and a pulse was issued; it does not prove the lift accepted or completed the request.

Hardware fail-safe biasing is required: software alone cannot guarantee GPIO levels during boot, reset or power loss.

## Limitations
- Initial installation downloads the Vosk Hindi model and Python dependencies.
- Hindi TTS uses eSpeak NG and may sound synthetic.
- Recognition latency and accuracy depend on the Pi, microphone and room acoustics.
- The generic 3.5-inch SPI display is not configured because its LCD controller has not yet been identified.
- This repository is a starter build and has not been tested on the user's physical lift or certified for lift use.
