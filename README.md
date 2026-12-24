# BIG Mixer

<p align="center"><img src="pc/big_mixer.png" alt="BIG Mixer red 50 logo" width="320"></p>

BIG Mixer pairs an ATmega328P board (Arduino Uno, Nano, or Pro Mini) with a Windows audio mixer. It has a minimalist black-and-red audio-console layout, mouse-controlled faders, keyboard controls, and USB serial support for the three-button Stream Deck.

## Download the Windows app

Open the repository's **Releases** page and download `BIGMixer.exe` from the newest release. Run it, enter the board's COM port in the app, then press **Connect**. Check **Start with Windows** to launch it at sign-in. The packaged app stores settings under `%APPDATA%\BIGMixer`.

Windows may show a SmartScreen prompt because the app is not code-signed.

## Pinout

| Control | Arduino pin | Connection / behavior |
| --- | --- | --- |
| Discord button | D7 | Button between D7 and GND; internal pull-up, active LOW |
| Spotify button | D6 | Button between D6 and GND; internal pull-up, active LOW |
| Mixer button | D5 | Button between D5 and GND; internal pull-up, active LOW |
| Encoder A (outer) | D2 | Internal pull-up; falling-edge interrupt input |
| Encoder C (middle) | GND | Common ground |
| Encoder B (outer) | D3 | Internal pull-up; direction input |

Use a three-pin encoder without a push switch. Connect all buttons and the encoder common to Arduino GND. The encoder direction can be reversed in the ISR in `firmware/firmware.ino` if clockwise reports counter-clockwise.

## Upload and quick serial test

1. Open `firmware/firmware.ino` in Arduino IDE, select the matching Uno/Nano/Pro Mini board and serial port, then upload.
2. Open **Tools → Serial Monitor** and set the baud rate to **115200**.
3. Tap D7: expect `DISCORD_SHORT`. Hold D7 for at least 450 ms: expect one `DISCORD_LONG` and no short event on release.
4. Repeat for D6, expecting `SPOTIFY_SHORT` or `SPOTIFY_LONG`.
5. Tap D5: expect `MIXER_CLICK` once after debounce.
6. Turn the encoder each way: expect `ENC_CW` and `ENC_CCW` lines. If directions are reversed, swap the CW/CCW labels in `encoderFallingEdge()`.

Close Serial Monitor before starting BIG Mixer, because only one program can normally open the board's COM port at a time.

## Run from source

Install Python 3 and the packages from the repository folder:

```powershell
py -m pip install -r .\pc\requirements.txt
py .\pc\streamdeck_bg.py
```

Set the serial port in the app window and click **Connect**. The app also lets you change the port, and saves it for the next launch. To change defaults, edit `PORT`, `STEP`, Discord hotkeys, and `GAME_EXES` near the top of `pc/streamdeck_bg.py`.

The app has master, Game, Discord, and Spotify faders. Spotify auto-detects Spotifast or Spotify, and Discord auto-detects Discord variants. Use the **Lookup** button under either fader to search active audio apps or enter an executable name manually; the choice is saved. Dragging a fader sets it to the mouse position. The encoder changes master volume in Normal Mode and the selected app in Mixer Mode. App volume control needs an active Windows audio session. The Mixer button stays labeled **MIXER**, dim in Normal Mode and bright with a raised look in Mixer Mode.

### Discord global keybinds

In Discord, open **User Settings → Keybinds** and add global keybinds matching `DISCORD_MUTE_KEY` (`Ctrl+Shift+M` by default) and `DISCORD_DEAFEN_KEY` (`Ctrl+Shift+D`). Choose **Toggle Mute** and **Toggle Deafen** respectively.

## Start with Windows

Check **Start with Windows** in the app. It creates a Startup-folder entry that launches BIG Mixer without a console window. Uncheck it to remove that entry. Mixer levels and the serial port are saved when Mixer Mode exits and when the app closes. Source runs save settings to `pc/mixer_settings.json`.

## Build the Windows app

On Windows with Python installed, run this from the repository folder:

```powershell
Set-ExecutionPolicy -Scope Process Bypass
.\pc\build_windows.ps1
```

The standalone app is written to `dist/BIGMixer.exe`. GitHub Actions builds and attaches an `.exe` to a release when a version tag such as `v1.4.0` is pushed.

## Controls

| Event | Normal Mode | Mixer Mode |
| --- | --- | --- |
| `DISCORD_SHORT` | Discord mute hotkey | Select Discord session |
| `DISCORD_LONG` | Discord deafen hotkey | Select Discord session |
| `SPOTIFY_SHORT` | Media play/pause | Select Spotify session |
| `SPOTIFY_LONG` | Next track | Select Spotify session |
| `ENC_CW` / `ENC_CCW` | Windows master volume ±5% | Active app session volume ±5% |
| `MIXER_CLICK` | Enter Mixer Mode and select foreground game | Save levels and return to Normal Mode |

When Mixer Mode starts, BIG Mixer selects the foreground process as the game unless it is `discord.exe`, `spotify.exe`, or `explorer.exe`; if unavailable it tries `GAME_EXES`. With the app focused, **1/2/3** select Game/Discord/Spotify, **Up/Down** adjust the selected mixer, and **M** toggles Mixer Mode. The **Quick Actions** buttons send Discord mute/deafen and Spotify play/pause/next commands.
