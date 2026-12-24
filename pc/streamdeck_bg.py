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
    APP_DATA_DIR = Path(os.environ.get("APPDATA", Path.home())) / "BIGMixer"
else:
    APP_DATA_DIR = Path(__file__).resolve().parent
SETTINGS_PATH = APP_DATA_DIR / "mixer_settings.json"
STARTUP_VBS = Path(os.environ.get("APPDATA", "")) / (
    "Microsoft/Windows/Start Menu/Programs/Startup/BIG Mixer.vbs"
)
LEGACY_STARTUP_VBS = STARTUP_VBS.with_name("DIY Stream Deck.vbs")
LEGACY_SETTINGS_PATH = Path(os.environ.get("APPDATA", Path.home())) / (
    "DIYStreamDeckMixer/mixer_settings.json"
)
IGNORED_EXES = {"discord.exe", "spotify.exe", "explorer.exe"}
APP_CANDIDATES = {
    "discord": ("discord.exe", "discordptb.exe", "discordcanary.exe"),
    "spotify": ("spotifast.exe", "spotify.exe"),
}
TARGET_NAMES = {"game": "Game", "discord": "Discord", "spotify": "Spotify"}


def resource_path(filename):
    bundle_dir = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return bundle_dir / filename


ICON_PATH = resource_path("big_mixer.ico")
ICON_PNG_PATH = resource_path("big_mixer.png")


def load_volumes():
    values = {"game": 1.0, "discord": 1.0, "spotify": 1.0}
    path = SETTINGS_PATH
    if not path.exists() and LEGACY_SETTINGS_PATH.exists():
        path = LEGACY_SETTINGS_PATH
    try:
        with path.open("r", encoding="utf-8") as file:
            saved = json.load(file)
        for key in values:
            values[key] = max(0.0, min(1.0, float(saved.get(key, values[key]))))
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        pass
    return values


def load_port():
    path = SETTINGS_PATH
    if not path.exists() and LEGACY_SETTINGS_PATH.exists():
        path = LEGACY_SETTINGS_PATH
    try:
        with path.open("r", encoding="utf-8") as file:
            saved = json.load(file)
        return str(saved.get("port", PORT)).strip() or PORT
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        return PORT


def auto_detect_app_exes(sessions=None):
    sessions = all_sessions() if sessions is None else sessions
    available = {name for name in (session_exe(session) for session in sessions) if name}
    selected = {}
    for target, candidates in APP_CANDIDATES.items():
        selected[target] = next((name for name in candidates if name in available), candidates[0])
    return selected


def load_app_exes():
    try:
        detected = auto_detect_app_exes()
    except Exception:
        detected = {target: candidates[0] for target, candidates in APP_CANDIDATES.items()}
    path = SETTINGS_PATH
    if not path.exists() and LEGACY_SETTINGS_PATH.exists():
        path = LEGACY_SETTINGS_PATH
    try:
        with path.open("r", encoding="utf-8") as file:
            saved = json.load(file)
        stored = saved.get("app_exes", {})
        for target in APP_CANDIDATES:
            value = stored.get(target)
            if value:
                detected[target] = Path(str(value)).name.lower()
        return detected
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        return detected


def save_volumes(volumes, port=PORT, app_exes=None):
    SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
    with SETTINGS_PATH.open("w", encoding="utf-8") as file:
        json.dump({**volumes, "port": port, "app_exes": app_exes or {}}, file, indent=2)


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


def find_session(target, game_exe, app_exes=None):
    if target == "game":
        desired = {game_exe.lower()} if game_exe else set()
    else:
        configured = (app_exes or {}).get(target)
        desired = {configured.lower()} if configured else set()
    if not desired:
        return None
    for session in all_sessions():
        if session_exe(session) in desired and session.SimpleAudioVolume:
            return session.SimpleAudioVolume
    return None


def set_app_volume(target, game_exe, volume, app_exes=None):
    control = find_session(target, game_exe, app_exes)
    if control is not None:
        control.SetMasterVolume(max(0.0, min(1.0, volume)), None)
        return True
    return False


def get_app_volume(target, game_exe, app_exes=None):
    control = find_session(target, game_exe, app_exes)
    if control is not None:
        return control.GetMasterVolume()
    return None


def get_system_volume():
    return AudioUtilities.GetSpeakers().EndpointVolume.GetMasterVolumeLevelScalar()


def set_system_volume(volume):
    endpoint = AudioUtilities.GetSpeakers().EndpointVolume
    endpoint.SetMasterVolumeLevelScalar(max(0.0, min(1.0, volume)), None)


def startup_enabled():
    return STARTUP_VBS.exists() or LEGACY_STARTUP_VBS.exists()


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
    if not enabled and LEGACY_STARTUP_VBS.exists():
        LEGACY_STARTUP_VBS.unlink()


class CanvasFader(tk.Canvas):
    """Dark vertical fader with direct pointer-to-value mapping."""

    def __init__(self, parent, value, command, accent, **kwargs):
        super().__init__(
            parent, width=76, height=236, background="#121212", highlightthickness=0,
            borderwidth=0, **kwargs,
        )
        self.value = max(0.0, min(1.0, float(value)))
        self.command = command
        self.accent = accent
        self.top = 18
        self.bottom = 214
        self.center = 38
        self.bind("<Button-1>", self.pointer_changed)
        self.bind("<B1-Motion>", self.pointer_changed)
        self.draw()

    def pointer_changed(self, event):
        self.value = max(0.0, min(1.0, 1.0 - (event.y - self.top) / (self.bottom - self.top)))
        self.draw()
        self.command(self.value)

    def set(self, value):
        self.value = max(0.0, min(1.0, float(value)))
        self.draw()

    def draw(self):
        self.delete("all")
        x = self.center
        y = self.bottom - self.value * (self.bottom - self.top)
        self.create_line(x, self.top, x, self.bottom, fill="#050505", width=12, capstyle="round")
        self.create_line(x, y, x, self.bottom, fill=self.accent, width=5, capstyle="round")
        for tick in range(11):
            tick_y = self.top + tick * (self.bottom - self.top) / 10
            self.create_line(x + 12, tick_y, x + 17, tick_y, fill="#5A5A5A", width=1)
        self.create_rectangle(x - 17, y - 7, x + 10, y + 7, fill="#EAEAEA", outline="#6D6D6D", width=1)
        self.create_line(x - 12, y - 1, x + 6, y - 1, fill=self.accent, width=2)


class MixerApp:
    def __init__(self, root):
        comtypes.CoInitialize()
        self.root = root
        self.events = queue.Queue()
        self.volumes = load_volumes()
        self.app_exes = load_app_exes()
        self.serial_port = load_port()
        self.port_var = tk.StringVar(value=self.serial_port)
        self.serial_connection = None
        self.reconnect_requested = threading.Event()
        self.mixer_mode = False
        self.active_target = "game"
        self.game_exe = None
        self.last_external_exe = None
        self.system_volume = tk.DoubleVar(value=self.read_system_volume())
        self.app_values = {key: tk.DoubleVar(value=value) for key, value in self.volumes.items()}
        self.faders = {}
        self.percent_labels = {}
        self.app_name_labels = {}
        self.status = tk.StringVar(value=f"Waiting for board on {self.serial_port}…")
        self.mode_text = tk.StringVar(value="MIXER")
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
        bg = "#090909"
        panel = "#121212"
        self.root.title("BIG Mixer")
        self.root.configure(background=bg)
        self.root.geometry("900x590")
        self.root.minsize(820, 540)
        outer = ttk.Frame(self.root, padding=18, style="BIG.TFrame")
        outer.pack(fill="both", expand=True)

        header = ttk.Frame(outer, style="BIG.TFrame")
        header.pack(fill="x", pady=(0, 14))
        ttk.Label(header, text="BIG", style="Brand.TLabel").pack(side="left")
        ttk.Label(header, text="MIXER", style="Title.TLabel").pack(side="left", padx=(8, 18))
        ttk.Label(header, textvariable=self.status, style="Status.TLabel").pack(side="left", fill="x", expand=True)
        ttk.Checkbutton(
            header, text="Start with Windows", variable=self.startup_var,
            command=self.toggle_startup, style="BIG.TCheckbutton",
        ).pack(side="right", padx=(12, 0))

        body = ttk.Frame(outer, style="BIG.TFrame")
        body.pack(fill="both", expand=True)

        control = ttk.Frame(body, padding=16, style="Panel.TFrame", width=222)
        control.pack(side="left", fill="y", padx=(0, 14))
        control.pack_propagate(False)
        ttk.Label(control, text="CONTROL DECK", style="Section.TLabel").pack(anchor="w", pady=(0, 12))
        ttk.Label(control, text="SERIAL PORT", style="Section.TLabel").pack(anchor="w", pady=(0, 5))
        port_row = ttk.Frame(control, style="Panel.TFrame")
        port_row.pack(fill="x", pady=(0, 12))
        ttk.Entry(port_row, textvariable=self.port_var, width=9, style="BIG.TEntry").pack(
            side="left", fill="x", expand=True, padx=(0, 5)
        )
        ttk.Button(port_row, text="CONNECT", command=self.reconnect_serial, style="Deck.TButton").pack(
            side="left"
        )
        self.mode_button = ttk.Button(
            control, textvariable=self.mode_text, command=self.toggle_mode, style="ModeOff.TButton"
        )
        self.mode_button.pack(fill="x", pady=(0, 10))
        ttk.Label(control, textvariable=self.target_text, style="Target.TLabel").pack(anchor="w", pady=(3, 18))

        ttk.Label(control, text="SELECT CHANNEL", style="Section.TLabel").pack(anchor="w", pady=(0, 7))
        for index, target in enumerate(("game", "discord", "spotify"), start=1):
            ttk.Button(
                control, text=f"{index}    {TARGET_NAMES[target].upper()}",
                command=lambda name=target: self.select_target(name), style="Deck.TButton",
            ).pack(fill="x", pady=3)

        ttk.Separator(control).pack(fill="x", pady=14)
        ttk.Label(control, text="KEYS", style="Section.TLabel").pack(anchor="w", pady=(0, 5))
        ttk.Label(
            control, text="1 / 2 / 3  Select channel\n↑ / ↓  Adjust fader\nM  Toggle Mixer Mode",
            style="Hint.TLabel", justify="left",
        ).pack(anchor="w")

        mixer = ttk.Frame(body, padding=16, style="Panel.TFrame")
        mixer.pack(side="left", fill="both", expand=True)
        ttk.Label(mixer, text="MAIN MIX", style="Section.TLabel").pack(anchor="w", pady=(0, 10))
        channels = ttk.Frame(mixer, style="Panel.TFrame")
        channels.pack(fill="both", expand=True)

        channel_specs = (
            ("master", "MASTER", self.system_volume.get(), "#E21824"),
            ("game", "GAME", self.volumes["game"], "#B70E19"),
            ("discord", "DISCORD", self.volumes["discord"], "#F02B36"),
            ("spotify", "SPOTIFY", self.volumes["spotify"], "#8C0C14"),
        )
        for column, (key, title, value, accent) in enumerate(channel_specs):
            strip = ttk.Frame(channels, padding=(10, 8, 10, 8), style="Strip.TFrame")
            strip.grid(row=0, column=column, sticky="nsew", padx=5, pady=3)
            channels.columnconfigure(column, weight=1, uniform="channel")
            ttk.Label(strip, text=title, style="Channel.TLabel").pack(pady=(2, 8))
            if key in self.app_exes:
                app_label = ttk.Label(strip, text=self.app_exes[key], style="AppName.TLabel")
                app_label.pack(pady=(0, 3))
                self.app_name_labels[key] = app_label
            label = ttk.Label(strip, text=f"{round(value * 100)}%", style="Value.TLabel")
            label.pack(pady=(0, 2))
            self.percent_labels[key] = label
            if key == "master":
                callback = self.apply_system_volume
            else:
                callback = lambda amount, name=key: self.set_app_fader(name, amount)
            fader = CanvasFader(strip, value=value, command=callback, accent=accent)
            fader.pack(fill="y", expand=True, pady=3)
            self.faders[key] = fader
            if key in self.app_exes:
                ttk.Button(
                    strip, text="LOOKUP", command=lambda name=key: self.open_app_lookup(name),
                    style="Deck.TButton",
                ).pack(fill="x", pady=(3, 0))

        transport = ttk.Frame(mixer, style="Panel.TFrame")
        transport.pack(fill="x", pady=(12, 0))
        ttk.Label(transport, text="QUICK ACTIONS", style="Section.TLabel").pack(anchor="w", pady=(0, 7))
        actions = ttk.Frame(transport, style="Panel.TFrame")
        actions.pack(fill="x")
        for text, callback in (
            ("DISCORD MUTE", lambda: self.send_key(DISCORD_MUTE_KEY)),
            ("DISCORD DEAFEN", lambda: self.send_key(DISCORD_DEAFEN_KEY)),
            ("SPOTIFY PLAY / PAUSE", lambda: self.send_key("play/pause media")),
            ("NEXT TRACK", lambda: self.send_key("next track")),
        ):
            ttk.Button(actions, text=text, command=callback, style="Deck.TButton").pack(
                side="left", fill="x", expand=True, padx=3
            )

    def remember_foreground(self, _event=None):
        exe = foreground_exe()
        own_exe = Path(sys.executable).name.lower()
        if exe and exe not in IGNORED_EXES and exe != own_exe:
            self.last_external_exe = exe

    def serial_worker(self):
        while True:
            port = self.serial_port
            try:
                with serial.Serial(port, BAUD, timeout=None) as board:
                    self.serial_connection = board
                    self.reconnect_requested.clear()
                    self.events.put(("status", f"Connected on {port}"))
                    while True:
                        raw = board.readline()
                        if self.reconnect_requested.is_set():
                            break
                        event = raw.decode("ascii", errors="ignore").strip()
                        if event:
                            self.events.put(("event", event))
            except (serial.SerialException, OSError) as error:
                self.events.put(("status", f"Board not connected on {port}; retrying: {error}"))
            finally:
                self.serial_connection = None
            if not self.reconnect_requested.is_set():
                time.sleep(2)
            self.reconnect_requested.clear()

    def reconnect_serial(self):
        port = self.port_var.get().strip()
        if not port:
            self.status.set("Enter a serial port such as COM3")
            return
        self.serial_port = port
        self.reconnect_requested.set()
        if self.serial_connection is not None:
            try:
                self.serial_connection.cancel_read()
            except (serial.SerialException, OSError):
                pass
        self.status.set(f"Connecting to {port}…")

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
                live = get_app_volume("game", self.game_exe, self.app_exes)
                if live is not None:
                    self.volumes["game"] = live
                    self.app_values["game"].set(live)
                    self.faders["game"].set(live)
                    self.percent_labels["game"].config(text=f"{round(live * 100)}%")
                self.status.set(f"Mixer Mode on · game: {self.game_exe or 'choose a game session'}")
            except Exception as error:
                self.status.set(f"Mixer Mode on · audio session lookup failed: {error}")
        else:
            save_volumes(self.volumes, self.serial_port, self.app_exes)
            self.status.set(f"Connected on {self.serial_port} · settings saved")
        self.mode_text.set(
            "MIXER"
        )
        self.mode_button.configure(style="ModeOn.TButton" if self.mixer_mode else "ModeOff.TButton")
        self.update_target_label()

    def select_target(self, target):
        self.active_target = target
        self.update_target_label()
        try:
            live = get_app_volume(target, self.game_exe, self.app_exes)
            if live is not None:
                self.volumes[target] = live
                self.app_values[target].set(live)
                self.faders[target].set(live)
                self.percent_labels[target].config(text=f"{round(live * 100)}%")
        except Exception as error:
            self.status.set(f"{TARGET_NAMES[target]} session lookup failed: {error}")

    def set_app_fader(self, target, value):
        self.active_target = target
        self.update_target_label()
        self.apply_app_volume(target, value)

    def open_app_lookup(self, target):
        dialog = tk.Toplevel(self.root)
        dialog.title(f"Find {TARGET_NAMES[target]} audio app")
        dialog.configure(background="#090909")
        dialog.geometry("430x440")
        dialog.transient(self.root)
        dialog.grab_set()

        frame = ttk.Frame(dialog, padding=16, style="BIG.TFrame")
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text=f"LOOK UP {TARGET_NAMES[target].upper()}", style="Title.TLabel").pack(anchor="w")
        ttk.Label(
            frame, text="Search active audio apps, or enter an .exe name below.", style="Status.TLabel"
        ).pack(anchor="w", pady=(4, 10))

        search = tk.StringVar()
        ttk.Entry(frame, textvariable=search, style="BIG.TEntry").pack(fill="x", pady=(0, 8))
        listbox = tk.Listbox(
            frame, height=12, background="#121212", foreground="#F2F2F2",
            selectbackground="#76151A", selectforeground="#FFFFFF",
            highlightthickness=0, borderwidth=0, activestyle="none",
        )
        listbox.pack(fill="both", expand=True)
        entries = []
        query_error = None
        try:
            seen = set()
            for session in all_sessions():
                exe = session_exe(session)
                if not exe or exe in seen:
                    continue
                seen.add(exe)
                try:
                    display = str(session.DisplayName or exe)
                except Exception:
                    display = exe
                entries.append((display, exe))
        except Exception as error:
            query_error = error

        available_exes = {exe for _display, exe in entries}
        for exe in APP_CANDIDATES[target]:
            if exe not in available_exes:
                entries.append((f"{exe} (not active yet)", exe))
        if self.app_exes[target] not in {exe for _display, exe in entries}:
            entries.append((f"{self.app_exes[target]} (current mapping)", self.app_exes[target]))
        entries.sort(key=lambda item: (item[0].lower(), item[1]))

        def refresh_list(*_args):
            needle = search.get().strip().lower()
            listbox.delete(0, tk.END)
            for display, exe in entries:
                if needle in display.lower() or needle in exe.lower():
                    listbox.insert(tk.END, f"{display}  —  {exe}")

        def take_selection(_event=None):
            selection = listbox.curselection()
            if not selection:
                return
            shown = listbox.get(selection[0])
            exe = shown.rsplit("—", 1)[-1].strip()
            manual_var.set(exe)

        def apply_mapping():
            value = manual_var.get().strip()
            if not value:
                self.status.set("Select an app or enter its executable name")
                return
            value = Path(value).name.lower()
            if not value.endswith(".exe"):
                value += ".exe"
            self.app_exes[target] = value
            self.app_name_labels[target].config(text=value)
            try:
                save_volumes(self.volumes, self.serial_port, self.app_exes)
            except OSError as error:
                self.status.set(f"Could not save app mapping: {error}")
            self.status.set(f"{TARGET_NAMES[target]} fader uses {value}")
            self.select_target(target)
            dialog.destroy()

        listbox.bind("<<ListboxSelect>>", take_selection)
        listbox.bind("<Double-1>", lambda _event: apply_mapping())
        search.trace_add("write", refresh_list)
        refresh_list()

        manual_var = tk.StringVar(value=self.app_exes[target])
        ttk.Label(frame, text="Executable name", style="Status.TLabel").pack(anchor="w", pady=(9, 4))
        ttk.Entry(frame, textvariable=manual_var, style="BIG.TEntry").pack(fill="x")
        ttk.Button(frame, text="USE THIS APP", command=apply_mapping, style="Accent.TButton").pack(
            fill="x", pady=(10, 0)
        )
        if query_error:
            self.status.set(f"Audio-app lookup unavailable: {query_error}")

    def update_target_label(self):
        self.target_text.set(f"Selected: {TARGET_NAMES[self.active_target]}")

    def adjust_selected(self, amount):
        if self.mixer_mode:
            target = self.active_target
            value = max(0.0, min(1.0, self.app_values[target].get() + amount))
            self.app_values[target].set(value)
            self.faders[target].set(value)
            self.apply_app_volume(target, value)
        else:
            value = max(0.0, min(1.0, self.system_volume.get() + amount))
            self.system_volume.set(value)
            self.faders["master"].set(value)
            set_system_volume(value)

    def apply_app_volume(self, target, value):
        try:
            self.volumes[target] = max(0.0, min(1.0, value))
            self.app_values[target].set(self.volumes[target])
            self.faders[target].set(self.volumes[target])
            self.percent_labels[target].config(text=f"{round(self.volumes[target] * 100)}%")
            found = set_app_volume(target, self.game_exe, self.volumes[target], self.app_exes)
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
            self.system_volume.set(value)
            self.faders["master"].set(value)
            self.percent_labels["master"].config(text=f"{round(value * 100)}%")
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
            current = get_system_volume()
            self.system_volume.set(current)
            self.faders["master"].set(current)
            self.percent_labels["master"].config(text=f"{round(current * 100)}%")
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
            save_volumes(self.volumes, self.serial_port, self.app_exes)
        except OSError:
            pass
        self.root.destroy()

    def send_key(self, key):
        try:
            keyboard.press_and_release(key)
            self.status.set(f"Sent {key}")
        except Exception as error:
            self.status.set(f"Keyboard action failed: {error}")


def main():
    root = tk.Tk()
    if ICON_PNG_PATH.exists():
        try:
            root._big_mixer_icon = tk.PhotoImage(file=str(ICON_PNG_PATH))
            root.iconphoto(True, root._big_mixer_icon)
        except tk.TclError:
            pass
    if ICON_PATH.exists():
        try:
            root.iconbitmap(str(ICON_PATH))
        except tk.TclError:
            pass
    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except tk.TclError:
        pass
    bg = "#090909"
    panel = "#121212"
    strip = "#1A1A1A"
    text = "#F2F2F2"
    muted = "#9A9A9A"
    accent = "#E21824"
    style.configure("BIG.TFrame", background=bg)
    style.configure("Panel.TFrame", background=panel)
    style.configure("Strip.TFrame", background=strip)
    style.configure("BIG.TLabel", background=bg, foreground=text, font=("Segoe UI", 10))
    style.configure("Brand.TLabel", background=bg, foreground=accent, font=("Segoe UI", 25, "bold"))
    style.configure("Title.TLabel", background=bg, foreground=text, font=("Segoe UI", 25, "bold"))
    style.configure("Status.TLabel", background=bg, foreground=muted, font=("Segoe UI", 9))
    style.configure("Section.TLabel", background=panel, foreground=muted, font=("Segoe UI", 9, "bold"))
    style.configure("Channel.TLabel", background=strip, foreground=text, font=("Segoe UI", 10, "bold"))
    style.configure("AppName.TLabel", background=strip, foreground=muted, font=("Segoe UI", 8))
    style.configure("Value.TLabel", background=strip, foreground=text, font=("Segoe UI", 12, "bold"))
    style.configure("Target.TLabel", background=panel, foreground=accent, font=("Segoe UI", 10, "bold"))
    style.configure("Hint.TLabel", background=panel, foreground=muted, font=("Segoe UI", 9), lineheight=18)
    style.configure(
        "Accent.TButton", background=accent, foreground="#050505",
        font=("Segoe UI", 9, "bold"), padding=(10, 10), borderwidth=0,
    )
    style.map("Accent.TButton", background=[("active", "#FF4650"), ("pressed", "#B5101A")])
    style.configure(
        "ModeOff.TButton", background="#242424", foreground="#757575",
        font=("Segoe UI", 11, "bold"), padding=(14, 8), borderwidth=0, relief="flat",
    )
    style.map("ModeOff.TButton", background=[("active", "#363636"), ("pressed", "#1E1E1E")])
    style.configure(
        "ModeOn.TButton", background="#E21824", foreground="#050505",
        font=("Segoe UI", 11, "bold"), padding=(14, 11), borderwidth=3, relief="raised",
    )
    style.map("ModeOn.TButton", background=[("active", "#FF6870"), ("pressed", "#B5101A")])
    style.configure(
        "Deck.TButton", background="#202020", foreground=text,
        font=("Segoe UI", 8, "bold"), padding=(8, 8), borderwidth=0,
    )
    style.map("Deck.TButton", background=[("active", "#3A1719"), ("pressed", "#E21824")])
    style.configure("BIG.TCheckbutton", background=bg, foreground=text, font=("Segoe UI", 9))
    style.map("BIG.TCheckbutton", background=[("active", bg)], foreground=[("active", text)])
    style.configure(
        "BIG.TEntry", fieldbackground="#202020", background="#202020",
        foreground=text, bordercolor="#363636", padding=6,
    )
    style.configure("TSeparator", background="#363636")
    MixerApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
