# DIY 3-button + rotary Stream Deck

This project pairs an ATmega328P board (Arduino Uno, Nano, or Pro Mini) with a small Windows mixer app. The app provides mouse sliders and keyboard controls, and listens to the Stream Deck over USB serial at 115200 baud. Its serial reader blocks while idle to keep CPU use low. GitHub Releases can distribute a standalone Windows `.exe`; the source remains available for Arduino and Python users.

## Download the Windows app

After a release is published, open the repository's **Releases** page and download `DIYStreamDeckMixer.exe` from the newest release. Run it, set the board's COM port in the source before building if it is not `COM3`, and check **Start with Windows** in the app if you want it to open at sign-in. The packaged app stores mixer settings under `%APPDATA%\DIYStreamDeckMixer`.

The Windows build is not code-signed, so Windows may show a SmartScreen prompt when it first runs. Only download and run a build you trust.

## Pinout

| Control | Arduino pin | Connection / behavior |
| --- | --- | --- |
| Discord button | D7 | Button between D7 and GND; internal pull-up, active LOW |
| Spotify button | D6 | Button between D6 and GND; internal pull-up, active LOW |
| Mixer button | D5 | Button between D5 and GND; internal pull-up, active LOW |
| Encoder A (outer) | D2 | Internal pull-up; falling-edge interrupt input |
| Encoder C (middle) | GND | Common ground |
| Encoder B (outer) | D3 | Internal pull-up; direction input |

Use a three-pin encoder without a push switch. Connect all buttons and the encoder common to Arduino GND. The encoder direction can be reversed in the ISR in `firmware/firmware.ino` if the physical clockwise direction reports counter-clockwise.

## Upload and quick serial test

1. Open `firmware/firmware.ino` in Arduino IDE, select the matching Uno/Nano/Pro Mini board and serial port, then upload.
2. Open **Tools → Serial Monitor** and set the baud rate to **115200** (line endings do not matter).
3. Tap D7: expect `DISCORD_SHORT`. Hold D7 for at least 450 ms: expect one `DISCORD_LONG` and no short event on release.
4. Repeat for D6, expecting `SPOTIFY_SHORT` or `SPOTIFY_LONG`.
5. Tap D5: expect `MIXER_CLICK` once as the press is debounced.
6. Turn the encoder each way: expect `ENC_CW` and `ENC_CCW` lines. If directions are reversed, swap the CW/CCW labels in `encoderFallingEdge()`.

Close Serial Monitor before starting the Windows companion, because only one program can normally open the board's COM port at a time.

## Windows mixer app setup

Install Python 3, then open PowerShell and install the app's packages:

```powershell
py -m pip install -r "C:\path\to\project\outputs\pc\requirements.txt"
```

Set `PORT` near the top of `outputs/pc/streamdeck_bg.py` to the board's COM port. Optionally change `STEP`, the Discord keys, and `GAME_EXES`. Start the app with:

```powershell
py "C:\path\to\project\outputs\pc\streamdeck_bg.py"
```

The window has a Windows master-volume slider, Game/Discord/Spotify app sliders, a Mixer Mode button, and a **Start with Windows** checkbox. Windows app-volume sliders work when the selected app has an active audio session. If the game is not detected automatically, add its executable name to `GAME_EXES` near the top of the script.

### Discord global keybinds

In Discord, open **User Settings → Keybinds** and add global keybinds matching `DISCORD_MUTE_KEY` (`Ctrl+Shift+M` by default) and `DISCORD_DEAFEN_KEY` (`Ctrl+Shift+D`). Choose **Toggle Mute** and **Toggle Deafen** respectively. Change either the Discord keybind or the Python setting if those combinations conflict with another app.

## Start silently with Windows

1. Start the mixer app once with the command above.
2. Check **Start with Windows** in the app window. This adds a Startup-folder entry. A source run uses `pythonw.exe`; the packaged `.exe` launches directly without a console window.
3. Leave the checkbox checked. The app opens automatically on future Windows sign-ins. Uncheck it to remove the startup entry.

Mixer levels are saved to `outputs/pc/mixer_settings.json` when Mixer Mode is exited and when the app closes.

## Build the Windows app from source

On Windows with Python installed, open PowerShell in the `pc` folder and run:

```powershell
Set-ExecutionPolicy -Scope Process Bypass
.\build_windows.ps1
```

The standalone app is written to `dist/DIYStreamDeckMixer.exe`. The GitHub Actions workflow can also build an artifact manually, and creates a downloadable release when a version tag such as `v1.0.0` is pushed.

## Controls

| Event | Normal Mode | Mixer Mode |
| --- | --- | --- |
| `DISCORD_SHORT` | Discord mute hotkey | Select Discord session |
| `DISCORD_LONG` | Discord deafen hotkey | Select Discord session |
| `SPOTIFY_SHORT` | Media play/pause | Select Spotify session |
| `SPOTIFY_LONG` | Next track | Select Spotify session |
| `ENC_CW` / `ENC_CCW` | Windows master volume ±5% | Active app session volume ±5% |
| `MIXER_CLICK` | Enter Mixer Mode, select foreground game | Save levels and return to Normal Mode |

When Mixer Mode starts, the app selects the foreground process as the game unless it is `discord.exe`, `spotify.exe`, or `explorer.exe`; if that is unavailable it tries `GAME_EXES`. App session levels are clamped to 0–100% and stored by target (`game`, `discord`, `spotify`). In the app window, click a target button to select it and drag its slider to adjust it. With the window focused, **1/2/3** select Game/Discord/Spotify, **Up/Down** adjust the selected mixer, and **M** toggles Mixer Mode.
