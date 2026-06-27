# Butler On Board

Local Raspberry Pi assistant with a neon "butler" face, voice/text input, Home Assistant actions, user preferences, admin approval, routines, and service connectors.

This repository contains the current alpha running on the Pi. Runtime secrets, local databases, logs, backups, and screenshots are intentionally excluded.

## What Is Included

- `scripts/butler_web.py` - local HTTP server on port `8765`
- `scripts/butler_ui.html` - user-facing Butler interface
- `scripts/butler_admin.html` - protected admin backend
- `scripts/butler_face.html` and `scripts/butler_face_lab.html` - face display/lab
- `scripts/butler_cli.py` - safe local command/chat bridge
- `scripts/butler_tts.py` - Piper/espeak-ng text-to-speech wrapper
- `scripts/ha_whitelist_control.py` - Home Assistant whitelist executor
- `config/*.service.example` - systemd service examples
- `config/home_assistant.env.example` - Home Assistant env template
- `config/home_assistant_whitelist.json` - sanitized starter whitelist

## Security Notes

Before deploying, set a real admin password through environment variables:

```bash
export BUTLER_ADMIN_USER="Alfred"
export BUTLER_ADMIN_PASSWORD="replace-this-password"
```

Do not commit:

- `config/home_assistant.env`
- SQLite databases
- generated audio
- logs
- local backups
- screenshots
- real Home Assistant entity maps if they reveal private details

The public repo intentionally does not include `MorphSVGPlugin.min.js`. If you have a valid GSAP Club license, place it at:

```text
scripts/vendor/MorphSVGPlugin.min.js
```

The UI still works without it, but face morphing is smoother when the plugin is available.

## Quick Deploy Shape

The app currently assumes this layout on the Pi:

```text
/home/arnold/assistant
  config/
  scripts/
/mnt/downloads/assistant
  data/
  logs/
  tmp/
```

Typical service:

```bash
cd /home/arnold/assistant
cp config/home_assistant.env.example config/home_assistant.env
nano config/home_assistant.env
sudo cp config/butler-web.service.example /etc/systemd/system/butler-web.service
sudo systemctl daemon-reload
sudo systemctl enable --now butler-web.service
```

Then open:

```text
http://<pi-ip>:8765/
http://<pi-ip>:8765/admin
```

## Alpha Features

- User signup/login with admin approval
- Per-user background, voice, name, wake-word, and privacy preferences
- Conversation history per user
- Voice and text commands
- Live Butler face via SSE
- Admin dashboard for accounts, devices, routines, integrations, and TTS
- Timed routines
- Home Assistant whitelist actions
- Sonarr/Radarr API configuration
- Media playback through Home Assistant `media_player`
- TTS voice presets including a `Jarvis net` profile

## Validation

On the current Pi alpha, the latest checks were:

- `python3 -m py_compile` on server/TTS files
- browser JS syntax checks for UI/admin inline scripts
- HTTP checks for `/`, `/admin`, `/api/auth/login`, `/api/me/services`, `/api/voice/test`
- service state: `butler-web.service` active
