"""Small Windows mixer UI and serial companion for the DIY Stream Deck."""

import ctypes
import json
import os
import queue
import sys
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk

import comtypes
import keyboard
import serial
from pycaw.pycaw import AudioUtilities


# User configuration
PORT = "COM3"
BAUD = 115200
STEP = 0.05
DISCORD_MUTE_KEY = "ctrl+shift+m"
DISCORD_DEAFEN_KEY = "ctrl+shift+d"
GAME_EXES = {"game.exe", "valorant-win64-shipping.exe", "cs2.exe", "eldenring.exe"}

if getattr(sys, "frozen", False):
    APP_DATA_DIR = Path(os.environ.get("APPDATA", Path.home())) / "DIYStreamDeckMixer"
else:
    APP_DATA_DIR = Path(__file__).resolve().parent
SETTINGS_PATH = APP_DATA_DIR / "mixer_settings.json"
STARTUP_VBS = Path(os.environ.get("APPDATA", "")) / (
    "Microsoft/Windows/Start Menu/Programs/Startup/DIY Stream Deck.vbs"
)
IGNORED_EXES = {"discord.exe", "spotify.exe", "explorer.exe"}
APP_EXES = {"discord": "discord.exe", "spotify": "spotify.exe"}
TARGET_NAMES = {"game": "Game", "discord": "Discord", "spotify": "Spotify"}


def load_volumes():
    values = {"game": 1.0, "discord": 1.0, "spotify": 1.0}
    try:
        with SETTINGS_PATH.open("r", encoding="utf-8") as file:
            saved = json.load(file)
        for key in values:
            values[key] = max(0.0, min(1.0, float(saved.get(key, values[key]))))
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        pass
    return values


def save_volumes(volumes):
    with SETTINGS_PATH.open("w", encoding="utf-8") as file:
        json.dump(volumes, file, indent=2)


def foreground_exe():
    """Return the foreground process executable basename without psutil."""
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    user32.GetForegroundWindow.restype = ctypes.c_void_p
    user32.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
    user32.GetWindowThreadProcessId.restype = ctypes.c_ulong
    kernel32.OpenProcess.argtypes = [ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
    kernel32.OpenProcess.restype = ctypes.c_void_p
    kernel32.QueryFullProcessImageNameW.argtypes = [
        ctypes.c_void_p, ctypes.c_ulong, ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_ulong)
    ]
    kernel32.QueryFullProcessImageNameW.restype = ctypes.c_int
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    kernel32.CloseHandle.restype = ctypes.c_int

    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return None
    process_id = ctypes.c_ulong()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(process_id))
    if not process_id.value:
        return None
    handle = kernel32.OpenProcess(0x1000, False, process_id.value)
    if not handle:
        return None
    try:
        buffer = ctypes.create_unicode_buffer(32768)
        length = ctypes.c_ulong(len(buffer))
        if kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(length)):
            return os.path.basename(buffer.value).lower()
        return None
    finally:
        kernel32.CloseHandle(handle)


def session_exe(session):
    try:
        process = session.Process
        return process.name().lower() if process else None
    except (OSError, AttributeError):
        return None


def all_sessions():
    return AudioUtilities.GetAllSessions()


def game_exe_for(sessions, remembered=None):
    foreground = foreground_exe()
    if foreground and foreground not in IGNORED_EXES and foreground != Path(sys.executable).name.lower():
        return foreground
    if remembered and remembered not in IGNORED_EXES:
        return remembered
    available = {session_exe(session) for session in sessions}
    for exe in GAME_EXES:
        if exe.lower() in available:
            return exe.lower()
    return None


def find_session(target, game_exe):
    desired = APP_EXES.get(target) if target != "game" else game_exe
    if not desired:
        return None
    for session in all_sessions():
        if session_exe(session) == desired.lower() and session.SimpleAudioVolume:
            return session.SimpleAudioVolume
    return None


def set_app_volume(target, game_exe, volume):
    control = find_session(target, game_exe)
    if control is not None:
        control.SetMasterVolume(max(0.0, min(1.0, volume)), None)
        return True
    return False


def get_app_volume(target, game_exe):
    control = find_session(target, game_exe)
    if control is not None:
        return control.GetMasterVolume()
    return None


def get_system_volume():
    return AudioUtilities.GetSpeakers().EndpointVolume.GetMasterVolumeLevelScalar()


def set_system_volume(volume):
    endpoint = AudioUtilities.GetSpeakers().EndpointVolume
    endpoint.SetMasterVolumeLevelScalar(max(0.0, min(1.0, volume)), None)


def startup_enabled():
    return STARTUP_VBS.exists()


def set_startup_enabled(enabled):
    if enabled:
        if getattr(sys, "frozen", False):
            executable = Path(sys.executable).resolve()
            show_window = 1  # The PyInstaller build has no console and is a GUI app.
        else:
            executable = Path(sys.executable).with_name("pythonw.exe")
            show_window = 0
            if not executable.exists():
                raise FileNotFoundError(f"Could not find {executable}")
        STARTUP_VBS.parent.mkdir(parents=True, exist_ok=True)
        if getattr(sys, "frozen", False):
            command = f'"{executable}"'
        else:
            command = f'"{executable}" "{Path(__file__).resolve()}"'
        script = (
            'Set shell = CreateObject("WScript.Shell")\n'
            f'shell.Run "{command.replace(chr(34), chr(34) * 2)}", {show_window}, False\n'
        )
        STARTUP_VBS.write_text(script, encoding="utf-8")
    elif STARTUP_VBS.exists():
        STARTUP_VBS.unlink()


class MixerApp:
    def __init__(self, root):
        comtypes.CoInitialize()
        self.root = root
        self.events = queue.Queue()
        self.volumes = load_volumes()
        self.mixer_mode = False
        self.active_target = "game"
        self.game_exe = None
        self.last_external_exe = None
        self.system_volume = tk.DoubleVar(value=self.read_system_volume())
        self.app_values = {key: tk.DoubleVar(value=value) for key, value in self.volumes.items()}
        self.status = tk.StringVar(value=f"Waiting for board on {PORT}…")
        self.mode_text = tk.StringVar(value="Normal Mode")
        self.target_text = tk.StringVar(value="Selected: Game")
        self.startup_var = tk.BooleanVar(value=startup_enabled())

        self.build_ui()
        self.root.bind("<FocusOut>", self.remember_foreground)
        self.root.bind("<Up>", lambda _event: self.adjust_selected(STEP))
        self.root.bind("<Down>", lambda _event: self.adjust_selected(-STEP))
        self.root.bind("<Key-1>", lambda _event: self.select_target("game"))
        self.root.bind("<Key-2>", lambda _event: self.select_target("discord"))
        self.root.bind("<Key-3>", lambda _event: self.select_target("spotify"))
        self.root.bind("<Key-m>", lambda _event: self.toggle_mode())
        self.root.protocol("WM_DELETE_WINDOW", self.close)

        threading.Thread(target=self.serial_worker, daemon=True).start()
        self.root.after(50, self.process_events)
        self.root.after(1000, self.refresh_status)

    def build_ui(self):
        self.root.title("DIY Stream Deck Mixer")
        self.root.geometry("520x440")
        self.root.minsize(480, 410)
        outer = ttk.Frame(self.root, padding=18)
        outer.pack(fill="both", expand=True)

        ttk.Label(outer, text="Stream Deck Mixer", font=("Segoe UI", 18, "bold")).pack(anchor="w")
        ttk.Label(outer, textvariable=self.status).pack(anchor="w", pady=(2, 12))

        mode_row = ttk.Frame(outer)
        mode_row.pack(fill="x", pady=(0, 12))
        self.mode_button = ttk.Button(mode_row, textvariable=self.mode_text, command=self.toggle_mode)
        self.mode_button.pack(side="left")
        ttk.Label(mode_row, textvariable=self.target_text).pack(side="left", padx=12)
        ttk.Checkbutton(
            mode_row, text="Start with Windows", variable=self.startup_var,
            command=self.toggle_startup,
        ).pack(side="right")

        ttk.Label(outer, text="Windows master volume").pack(anchor="w")
        ttk.Scale(
            outer, from_=0, to=1, variable=self.system_volume,
            command=lambda value: self.apply_system_volume(float(value)),
        ).pack(fill="x", pady=(3, 12))

        ttk.Label(outer, text="App mixer", font=("Segoe UI", 11, "bold")).pack(anchor="w")
        for target in ("game", "discord", "spotify"):
            row = ttk.Frame(outer)
            row.pack(fill="x", pady=5)
            ttk.Button(
                row, text=TARGET_NAMES[target], width=10,
                command=lambda name=target: self.select_target(name),
            ).pack(side="left")
            ttk.Scale(
                row, from_=0, to=1, variable=self.app_values[target],
                command=lambda value, name=target: self.apply_app_volume(name, float(value)),
            ).pack(side="left", fill="x", expand=True, padx=10)
            self._percent_label = ttk.Label(row, width=5, text="100%")
            self._percent_label.pack(side="right")
            self.app_values[target].trace_add(
                "write", lambda *_args, name=target, label=self._percent_label: label.config(
                    text=f"{round(self.app_values[name].get() * 100)}%"
                )
            )

        ttk.Label(
            outer,
            text="Keys: 1/2/3 select Game/Discord/Spotify · ↑/↓ adjust selected · M toggles Mixer Mode",
            wraplength=480,
        ).pack(anchor="w", pady=(12, 0))
        ttk.Label(
            outer, text="Mixer Mode: Stream Deck encoder or selected app slider adjusts app volume."
        ).pack(anchor="w", pady=(4, 0))

    def remember_foreground(self, _event=None):
        exe = foreground_exe()
        own_exe = Path(sys.executable).name.lower()
        if exe and exe not in IGNORED_EXES and exe != own_exe:
            self.last_external_exe = exe

    def serial_worker(self):
        while True:
            try:
                with serial.Serial(PORT, BAUD, timeout=None) as board:
                    self.events.put(("status", f"Connected on {PORT}"))
                    while True:
                        event = board.readline().decode("ascii", errors="ignore").strip()
                        if event:
                            self.events.put(("event", event))
            except (serial.SerialException, OSError) as error:
                self.events.put(("status", f"Board disconnected; retrying: {error}"))
                time.sleep(2)

    def process_events(self):
        try:
            while True:
                kind, value = self.events.get_nowait()
                if kind == "status":
                    self.status.set(value)
                else:
                    try:
                        self.handle_event(value)
                    except Exception as error:
                        self.status.set(f"{value} failed: {error}")
        except queue.Empty:
            pass
        self.root.after(50, self.process_events)

    def handle_event(self, event):
        if event == "MIXER_CLICK":
            self.toggle_mode()
        elif self.mixer_mode and event in {"DISCORD_SHORT", "DISCORD_LONG"}:
            self.select_target("discord")
        elif self.mixer_mode and event in {"SPOTIFY_SHORT", "SPOTIFY_LONG"}:
            self.select_target("spotify")
        elif event in {"ENC_CW", "ENC_CCW"}:
            self.adjust_selected(STEP if event == "ENC_CW" else -STEP)
            if not self.mixer_mode:
                self.status.set(f"{event}: master volume {round(self.system_volume.get() * 100)}%")
            else:
                self.status.set(
                    f"{event}: {TARGET_NAMES[self.active_target]} volume "
                    f"{round(self.app_values[self.active_target].get() * 100)}%"
                )
        elif not self.mixer_mode:
            if event == "DISCORD_SHORT":
                keyboard.press_and_release(DISCORD_MUTE_KEY)
            elif event == "DISCORD_LONG":
                keyboard.press_and_release(DISCORD_DEAFEN_KEY)
            elif event == "SPOTIFY_SHORT":
                keyboard.press_and_release("play/pause media")
            elif event == "SPOTIFY_LONG":
                keyboard.press_and_release("next track")

    def toggle_mode(self):
        self.mixer_mode = not self.mixer_mode
        if self.mixer_mode:
            self.active_target = "game"
            try:
                self.game_exe = game_exe_for(all_sessions(), self.last_external_exe)
                live = get_app_volume("game", self.game_exe)
                if live is not None:
                    self.volumes["game"] = live
                    self.app_values["game"].set(live)
                self.status.set(f"Mixer Mode on · game: {self.game_exe or 'choose a game session'}")
            except Exception as error:
                self.status.set(f"Mixer Mode on · audio session lookup failed: {error}")
        else:
            save_volumes(self.volumes)
            self.status.set(f"Connected on {PORT} · settings saved")
        self.mode_text.set("Mixer Mode · click to exit" if self.mixer_mode else "Normal Mode · click to mix")
        self.update_target_label()

    def select_target(self, target):
        self.active_target = target
        self.update_target_label()
        try:
            live = get_app_volume(target, self.game_exe)
            if live is not None:
                self.volumes[target] = live
                self.app_values[target].set(live)
        except Exception as error:
            self.status.set(f"{TARGET_NAMES[target]} session lookup failed: {error}")

    def update_target_label(self):
        self.target_text.set(f"Selected: {TARGET_NAMES[self.active_target]}")

    def adjust_selected(self, amount):
        if self.mixer_mode:
            target = self.active_target
            value = max(0.0, min(1.0, self.app_values[target].get() + amount))
            self.app_values[target].set(value)
            self.apply_app_volume(target, value)
        else:
            value = max(0.0, min(1.0, self.system_volume.get() + amount))
            self.system_volume.set(value)
            set_system_volume(value)

    def apply_app_volume(self, target, value):
        try:
            self.volumes[target] = max(0.0, min(1.0, value))
            found = set_app_volume(target, self.game_exe, self.volumes[target])
            if found:
                self.status.set(f"{TARGET_NAMES[target]} volume set to {round(self.volumes[target] * 100)}%")
            else:
                self.status.set(
                    f"No active {TARGET_NAMES[target]} audio session; play audio in that app first"
                )
        except Exception as error:
            self.status.set(f"App volume control failed: {error}")

    def apply_system_volume(self, value):
        try:
            set_system_volume(value)
            self.status.set(f"Master volume set to {round(value * 100)}%")
        except Exception as error:
            self.status.set(f"Master volume control failed: {error}")

    def read_system_volume(self):
        try:
            return get_system_volume()
        except Exception:
            return 1.0

    def refresh_status(self):
        try:
            self.system_volume.set(get_system_volume())
        except Exception:
            pass
        self.root.after(1000, self.refresh_status)

    def toggle_startup(self):
        try:
            set_startup_enabled(self.startup_var.get())
        except OSError as error:
            self.startup_var.set(startup_enabled())
            messagebox.showerror("Startup setting", str(error), parent=self.root)

    def close(self):
        try:
            save_volumes(self.volumes)
        except OSError:
            pass
        self.root.destroy()


def main():
    root = tk.Tk()
    try:
        ttk.Style().theme_use("vista")
    except tk.TclError:
        pass
    MixerApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
