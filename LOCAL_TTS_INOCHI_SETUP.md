# Local TTS + Inochi2D Setup

This project is now wired so that:

- desktop chat replies use the desktop TTS engine
- `game_watcher` replies also use the same desktop TTS engine
- the default provider is `Style-Bert-VITS2`
- mouth-open strength is computed from the real output waveform
- tray tools can check the TTS backend, list audio devices, and show a lip sync monitor

## What Was Added

- `desktop_voice.py`
  Local desktop TTS provider layer with:
  - `edge`
  - `style_bert_vits2`
- `desktop_app.py`
  Tray additions:
  - `Check Voice Backend`
  - `List Audio Devices`
  - `Lip Sync Monitor`
  - `Game Watcher`
- `start_style_bert_vits2.bat`
  Helper script to start the local Style-Bert-VITS2 server

## Recommended Runtime Topology

Use this chain:

1. `Style-Bert-VITS2` generates speech locally
2. this desktop app plays the resulting WAV locally
3. audio is routed to a virtual output device such as `VB-CABLE`
4. `Inochi Session` listens to that device and drives mouth movement

This is the most practical local setup for your current Python desktop app.

## Install Requirements

In your `mcp_demo` environment:

```bash
pip install -r requirements.txt
pip install PyQt6 PyQt6-WebEngine edge-tts
```

If `pyaudio` installation fails on Windows, install it with a wheel that matches your Python version.

## Install Style-Bert-VITS2

Clone and set up Style-Bert-VITS2 in a separate folder:

```bash
git clone https://github.com/litagin02/Style-Bert-VITS2
cd Style-Bert-VITS2
```

Follow its official README to install model/runtime dependencies and download models.

Official source:

- https://github.com/litagin02/Style-Bert-VITS2

## Configure This Project

Edit `config.json`:

```json
"tts": {
  "provider": "style_bert_vits2",
  "lang": "zh-CN",
  "style_bert_vits2": {
    "base_url": "http://127.0.0.1:5001",
    "model_name": "your_model_name",
    "speaker_name": "your_speaker_name",
    "speaker_id": 0,
    "style": "Neutral",
    "style_weight": 1.0,
    "reference_audio_path": "",
    "audio_output_device_name": "CABLE Input"
  }
}
```

### Important Fields

- `model_name`
  The Style-Bert-VITS2 model name exposed by your server
- `speaker_name`
  Preferred when your model exposes named speakers
- `speaker_id`
  Used if you leave `speaker_name` empty
- `style`
  Manual style selection
- `reference_audio_path`
  Optional reference voice sample path
- `audio_output_device_name`
  A substring match against your Windows output device name

## Set Up Virtual Audio Routing

Install a virtual audio cable such as `VB-CABLE`.

Then:

1. Run the tray app
2. Open tray menu -> `List Audio Devices`
3. Copy the exact device name that corresponds to your virtual cable playback device
4. Put that string into:

```json
tts.style_bert_vits2.audio_output_device_name
```

Recommended value example:

```json
"audio_output_device_name": "CABLE Input"
```

## Start Style-Bert-VITS2

Set an environment variable once:

```bat
setx STYLE_BERT_VITS2_DIR "D:\AI\Style-Bert-VITS2"
```

Open a new terminal afterward, then run:

```bat
start_style_bert_vits2.bat
```

## Start the Desktop App

From this project:

```bash
python desktop_app.py
```

## Tray Actions

- `Check Voice Backend`
  Confirms whether the configured local Style-Bert-VITS2 server is reachable
- `List Audio Devices`
  Shows available audio output devices
- `Lip Sync Monitor`
  Shows:
  - current provider
  - backend status
  - configured output device
  - current mouth-open value
- `Game Watcher`
  Enables/disables the watcher that comments on the configured game window

## Inochi2D / Inochi Session

Recommended flow:

1. Open `Inochi Session`
2. Load your puppet
3. Enable microphone/audio-based mouth tracking
4. Select the virtual cable as the input source being monitored
5. Make sure the desktop app is outputting TTS to that same virtual cable

The in-app lip sync monitor helps you tune:

- `tts.lipsync.gain`
- `tts.lipsync.smoothing`
- `tts.lipsync.frame_ms`

## Suggested Tuning

If the mouth barely moves:

- increase `tts.lipsync.gain`

If the mouth jitters too much:

- increase `tts.lipsync.smoothing`

If motion feels delayed or too coarse:

- reduce `tts.lipsync.frame_ms`

## Game Watcher Notes

`game_watcher` is started from the tray app, not from `app.py`.

That means:

- desktop replies and watcher replies use the same TTS provider
- only one watcher instance runs
- tray enable/disable fully controls it

## If Something Fails

Check these in order:

1. `Check Voice Backend` must say reachable
2. `List Audio Devices` must show your target output device
3. `config.json` must point to the same `base_url` as your Style-Bert-VITS2 server
4. your model/speaker/style values must actually exist in Style-Bert-VITS2
5. `Inochi Session` must listen to the same virtual cable path that the desktop app outputs to
