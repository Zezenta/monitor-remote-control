# Monitor Remote Control

This project is a web-based remote control for the ASUS VG279Q1A (and other DDC/CI compatible monitors) from any device in your local network, such as your smartphone. It allows you to control monitor hardware settings, system volume, and media playback.

## Features
- **Hardware Control**: Adjust Brightness, Contrast, and Volume directly via DDC/CI.
- **System Volume**: Control Linux system volume using `pactl`.
- **Media Control**: Play/Pause, Skip, and Seek media players (Spotify, VLC, Chrome tabs).
- **YouTube Music Fix**: Special logic to handle Chrome's unresponsive media controls by migrating focus to a "Brave" instance.
- **Progress Sync**: Real-time progress bar and track length updates.
- **Dual Logs**: Console shows server requests, while `shell.log` tracks background command execution.

## Requirements
- **ddcutil**: To change monitor hardware settings.
- **pactl**: To control system audio.
- **playerctl**: To interact with MPRIS media players.
- **browser-playerctl**: A browser extension to expose individual Chrome/Chromium tabs as separate media players.
- **Python 3**: To run the backend server.

## Installation & Setup

1. **Install dependencies**:
   ```bash
   sudo pacman -S ddcutil playerctl libpulse
   ```
2. **Setup DDC/CI**: Ensure your user has permissions to access `/dev/i2c-*` devices.
3. **Browser Extension**: Install [browser-playerctl](https://github.com/beingmohit/browser-playerctl) in your browser to enable per-tab media control.
4. **Configure Bus**: Identify your monitor bus using `ddcutil detect` and update the `BUS` variable in `server.py`.

## Usage

1. **Start the server**:
   ```bash
   ./run.sh
   ```
2. **Access the remote**: Open your phone's browser and go to `http://<YOUR_PC_IP>:8090`.
3. **PWA Mode**: On iOS/Android, use "Add to Home Screen" for a full-screen, app-like experience.

## Technical Details

### YouTube Music Migration Logic
YouTube Music in Chrome often ignores `play-pause` or `position` commands via `playerctl`. This server implements a "Migration" trick:
- It detects if a player is YouTube Music.
- On the first interaction, it sends a `play` command to Chrome and then uses a "Brave" instance (which represents the active media focus) to handle subsequent `play-pause` and `seek` commands.

### The "Double Toggle" Fix
Some Chrome tabs don't expose track length metadata until they are interacted with. If the server detects a missing track length, it performs a silent "Double Play-Pause" to force the browser to expose the metadata via a Brave MPRIS instance.
