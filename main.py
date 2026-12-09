# -*- coding: utf-8 -*-
"""Incipit (formerly MusicIP): a Kodi music add-on for mixes and radio from the sound engine."""

from __future__ import annotations

import calendar
import datetime
import glob
import hashlib
import json
import os
import random
import sqlite3
import re
import shutil
import sys
import threading
import time
import unicodedata
from functools import partial
from urllib.parse import parse_qsl, urlencode, unquote
from xml.etree import ElementTree

import xbmc
import xbmcaddon
import xbmcgui
import xbmcplugin
import xbmcvfs

from mixassist import assist as mix_assist
from mixassist import dimensions as mix_assist_dimensions
from mixassist import cache as mix_assist_cache
from mixassist import chart as mix_assist_chart
from mixassist import claude as mix_assist_claude
from mixassist import checks as mix_assist_checks
from mixassist import library as mix_assist_library
from mixassist import trace as mix_assist_trace
from mixassist import usage as mix_assist_usage
from soundprint import client as soundprint
from soundprint import years as soundprint_years

import logs
import recent as recent_store
from logs import ADDON_ID, log_ai, log_checks, log_discovery, log_general, log_mixing, log_radio


ADDON = xbmcaddon.Addon()
ADDON_ID = ADDON.getAddonInfo("id")
ADDON_NAME = ADDON.getAddonInfo("name")
HANDLE = int(sys.argv[1]) if len(sys.argv) > 1 and str(sys.argv[1]).lstrip("-").isdigit() else -1
BASE_URL = sys.argv[0] if len(sys.argv) > 0 else ""

LAST_MIX_GENERATION_PARAMS: dict[str, dict] = {}
AUDIO_LIBRARY_FRESHNESS_CACHE = {"fetched_ts": 0, "payload": {}}
TRACK_METADATA_CACHE_SCHEMA_VERSION = 1
SONG_METADATA_PROPERTIES = [
    "title",
    "artist",
    "displayartist",
    "album",
    "albumartist",
    "genre",
    "file",
    "year",
    "duration",
    "track",
    "thumbnail",
    "fanart",
]
SONG_METADATA_SAFE_PROPERTIES = [
    "title",
    "artist",
    "album",
    "genre",
    "year",
    "duration",
    "thumbnail",
    "fanart",
]

KODI_MUSIC_TRACK_TEMPLATE_CACHE = None
KODI_MUSIC_TRACK_TEMPLATE_FALLBACK = "[%N. ]%A - %T"
KODI_MUSIC_TRACK_TEMPLATE_SETTING_CANDIDATES = [
    "musicfiles.trackformat",
    "musiclibrary.trackformat",
    "musicplayer.trackformat",
    "musicfiles.librarytrackformat",
]



class MusicIPError(Exception):
    """Raised for user-facing MusicIP failures."""


MUSICIP_KEYMAP_FILENAME = "incipit_mix_editing.xml"
MUSICIP_KEYMAP_CONTENT = r"""<?xml version="1.0" encoding="UTF-8"?>
<keymap>
  <window10502>
    <keyboard>
      <delete>RunPlugin(plugin://__ADDON_ID__/?action=keyboard_remove_from_mix)</delete>
      <del>RunPlugin(plugin://__ADDON_ID__/?action=keyboard_remove_from_mix)</del>
      <m>RunPlugin(plugin://__ADDON_ID__/?action=keyboard_more_like_this)</m>
      <l>RunPlugin(plugin://__ADDON_ID__/?action=keyboard_less_like_this)</l>
      <i>RunPlugin(plugin://__ADDON_ID__/?action=keyboard_info)</i>
    </keyboard>
    <remote>
      <info>RunPlugin(plugin://__ADDON_ID__/?action=keyboard_info)</info>
    </remote>
  </window10502>

  <MusicPlaylist>
    <keyboard>
      <delete>RunPlugin(plugin://__ADDON_ID__/?action=keyboard_remove_from_mix)</delete>
      <del>RunPlugin(plugin://__ADDON_ID__/?action=keyboard_remove_from_mix)</del>
      <m>RunPlugin(plugin://__ADDON_ID__/?action=keyboard_more_like_this)</m>
      <l>RunPlugin(plugin://__ADDON_ID__/?action=keyboard_less_like_this)</l>
      <i>RunPlugin(plugin://__ADDON_ID__/?action=keyboard_info)</i>
    </keyboard>
    <remote>
      <info>RunPlugin(plugin://__ADDON_ID__/?action=keyboard_info)</info>
    </remote>
  </MusicPlaylist>
</keymap>
""".replace("__ADDON_ID__", ADDON_ID)


def get_kodi_user_keymap_dir() -> str:
    path = xbmcvfs.translatePath("special://profile/keymaps")
    if not xbmcvfs.exists(path):
        xbmcvfs.mkdirs(path)
    return path


def get_musicip_user_keymap_path() -> str:
    return os.path.join(get_kodi_user_keymap_dir(), MUSICIP_KEYMAP_FILENAME)


def ensure_musicip_keymap_installed() -> None:
    target = get_musicip_user_keymap_path()
    current = ""
    try:
        if os.path.exists(target):
            with open(target, "r", encoding="utf-8") as fh:
                current = fh.read()
    except Exception as exc:
        log_general(f"Could not read existing MusicIP keymap: {exc}", xbmc.LOGWARNING)

    if current == MUSICIP_KEYMAP_CONTENT:
        return

    try:
        os.makedirs(os.path.dirname(target), exist_ok=True)
        with open(target, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(MUSICIP_KEYMAP_CONTENT)
        xbmc.executebuiltin("ReloadKeymaps")
        log_general(f"Installed MusicIP keymap to {target} and reloaded keymaps.", xbmc.LOGINFO)
    except Exception as exc:
        log_general(f"Could not install MusicIP keymap to {target}: {exc}", xbmc.LOGERROR)


def addon_url(**query: str) -> str:
    return f"{BASE_URL}?{urlencode(query)}"


def run_plugin_url(**query: str) -> str:
    return f"RunPlugin({addon_url(**query)})"


# Visible texts use plain ASCII punctuation: some skin fonts lack arrows, dots and typographic quotes. Letters
# (names from the library, like "Motörhead") stay as they are. AI-written texts are converted when shown.
# "»" stands for an arrow: skin fonts such as Roboto Condensed have no arrows (U+2190 ff.), but all have the
# angle quotes (Latin-1).
ARROW = "\u00bb"
PLAIN_PUNCTUATION = {
    "\u2018": "'", "\u2019": "'", "\u201a": "'", "\u201b": "'", "\u2032": "'",
    "\u201c": '"', "\u201d": '"', "\u201e": '"', "\u201f": '"', "\u2033": '"',
    "\u2010": "-", "\u2011": "-", "\u2012": "-", "\u2013": "-", "\u2014": "-", "\u2015": "-", "\u2212": "-",
    "\u2026": "...", "\u00b7": "|", "\u2022": "*", "\u00d7": "x",
    "\u2192": ARROW, "\u21d2": ARROW, "\u2190": "<-", "\u2194": "<->",
    "\u00a0": " ", "\u2009": " ", "\u202f": " ", "\u2007": " ",
}


def plain(text: object) -> str:
    """text with punctuation every skin font has: plain ASCII, and "»" for arrows (letters kept)."""
    return "".join(PLAIN_PUNCTUATION.get(ch, ch) for ch in str(text))


def notify(message: str, level=xbmcgui.NOTIFICATION_INFO, seconds: int = 5) -> None:
    xbmcgui.Dialog().notification(ADDON_NAME, plain(message), level, seconds * 1000)


class BackgroundProgress:
    """A small progress bar in the corner of the screen (Kodi's DialogProgressBG), closed even when the work fails.
    While one step takes longer than a few seconds, a running clock is added to its text, so a long step (a large
    mix, an AI call) visibly keeps going.

        with BackgroundProgress("More like this") as progress:
            progress(30, "Asking the suggestion engine")
    """

    TICK_SECONDS = 1.0
    SHOW_CLOCK_AFTER = 3

    def __init__(self, heading: str, tick: float | None = None):
        self.heading = heading
        self.dialog = None
        self.tick = self.TICK_SECONDS if tick is None else tick
        self.percent, self.text, self.step_started = 0, "", time.monotonic()
        self.lock = threading.Lock()
        self.stopped = threading.Event()
        self.thread: threading.Thread | None = None

    def __enter__(self) -> "BackgroundProgress":
        try:
            self.dialog = xbmcgui.DialogProgressBG()
            self.dialog.create(self.heading, "")
        except Exception:
            self.dialog = None
        if self.dialog is not None:
            self.thread = threading.Thread(target=self.heartbeat, daemon=True)
            self.thread.start()
        return self

    def __call__(self, percent: int, text: str) -> None:
        with self.lock:
            if text != self.text:
                self.step_started = time.monotonic()
            self.percent, self.text = max(0, min(100, int(percent))), text
        self.render()

    def render(self) -> None:
        if self.dialog is None:
            return
        with self.lock:
            elapsed = int(time.monotonic() - self.step_started)
            text = self.text if elapsed < self.SHOW_CLOCK_AFTER else f"{self.text} ({elapsed // 60}:{elapsed % 60:02d})"
            try:
                self.dialog.update(self.percent, self.heading, text)
            except Exception:
                pass

    def heartbeat(self) -> None:
        while not self.stopped.wait(self.tick):
            if self.text:
                self.render()

    def __exit__(self, *exc_info) -> None:
        self.stopped.set()
        if self.thread is not None:
            self.thread.join(timeout=2)
        if self.dialog is not None:
            try:
                self.dialog.close()
            except Exception:
                pass


# Listings are handed to Kodi in one call (addDirectoryItems) when they are complete, not one entry at a time: Kodi
# has crashed while an add-on was still adding entries to a listing (findings F14), and one call keeps that window
# as short as possible.
PENDING_DIRECTORY_ITEMS: list[tuple] = []


def add_directory_item(handle: int, url: str, listitem, isFolder: bool = False) -> None:
    PENDING_DIRECTORY_ITEMS.append((url, listitem, isFolder))


def end_directory(handle: int, succeeded: bool = True, updateListing: bool = False, cacheToDisc: bool = True) -> None:
    items = list(PENDING_DIRECTORY_ITEMS)
    PENDING_DIRECTORY_ITEMS.clear()
    if succeeded and items:
        apply_playing_background(handle, items)
        xbmcplugin.addDirectoryItems(handle, items, len(items))
    xbmcplugin.endOfDirectory(handle, succeeded=succeeded, updateListing=updateListing, cacheToDisc=cacheToDisc)


def get_setting(name: str, default: str = "") -> str:
    try:
        value = ADDON.getSetting(name)
        return value if value != "" else default
    except Exception:
        return default


def get_setting_bool(name: str, default: bool = False) -> bool:
    raw = get_setting(name, "true" if default else "false").strip().lower()
    return raw in ("true", "1", "yes", "on")


def get_setting_int(name: str, default: int) -> int:
    raw = get_setting(name, str(default))
    try:
        return int(raw)
    except (TypeError, ValueError):
        return default


def get_playlist_size() -> int:
    size = get_setting_int("playlist_size", 20)
    return max(1, size)


def get_mix_variety() -> int:
    return max(0, min(9, get_setting_int("mix_variety", 0)))


# Radio has its own variety, artist rule, naming and snippets for "Scan stations" (Settings > Radio); until
# 2026-10-29 it shared Mixing's (service.migrate_radio_settings copied them over once).
def get_radio_variety() -> int:
    return max(0, min(9, get_setting_int("radio_variety", 0)))


def get_radio_reject_size() -> int:
    return max(0, min(20, get_setting_int("radio_reject_size", 0)))


# Songs per refill of a checked station, and its first songs (2026-10-30 a setting, for experiments with drift; it
# was 6, before 2026-10-24 8): small steps meander smoothly, larger ones move in jumps.
RADIO_BATCH_SIZE_DEFAULT = 6
RADIO_BATCH_SIZE_RANGE = (2, 10)


def get_radio_batch_size() -> int:
    """Setting "Songs per refill"."""
    low, high = RADIO_BATCH_SIZE_RANGE
    return max(low, min(high, get_setting_int("radio_batch_size", 6)))  # RADIO_BATCH_SIZE_DEFAULT


def station_batch_size(state: dict) -> int:
    """The playing station's songs per refill: the setting as the station last followed it (service.
    follow_station_settings: since 2026-11-20 a change applies to the playing station's next refill; before, to the
    next station); the setting now for a station from before 2026-10-30."""
    low, high = RADIO_BATCH_SIZE_RANGE
    value = state.get("batch")
    return value if isinstance(value, int) and not isinstance(value, bool) and low <= value <= high else get_radio_batch_size()


def radio_naming_enabled() -> bool:
    """Setting "Name stations": the AI's short name instead of the picked song."""
    return get_setting_bool("radio_name_stations", True)


# Excerpt lengths of Discovery mode and "Scan stations", in seconds: Fibonacci numbers from 2, so the listener can
# browse very quickly or take their time to decide (the listener, 2026-11-12). Until then 5 to 60 in steps of 1.
EXCERPT_STEPS = (2, 3, 5, 8, 13, 21, 34, 55)
DEFAULT_EXCERPT_SECONDS = 21


def excerpt_step(value) -> int:
    """The nearest excerpt length of EXCERPT_STEPS (an older setting's 20 becomes 21, 60 becomes 55; a tie the longer)."""
    try:
        seconds = int(value)
    except (TypeError, ValueError):
        return DEFAULT_EXCERPT_SECONDS
    return min(EXCERPT_STEPS, key=lambda step: (abs(step - seconds), -step))


def get_radio_excerpt_seconds() -> int:
    return excerpt_step(get_setting_int("radio_excerpt_seconds", 21))


def get_radio_offset_percent() -> int:
    return max(0, min(90, get_setting_int("radio_offset_percent", 33)))


# --- The source of mixes: the sound engine, sound prints made on this computer (soundprint/). MusicIP made them
# until 2026-10-29; its code is kept dormant in musicip_dormant.py. ----------------------------------------------
def soundprint_data() -> str:
    return soundprint.data_folder(get_profile_dir())


SOUND_ENGINE_YEARS = {"stamp": None, "years": None}


def sound_engine_year(path: str):
    """The sound engine's (year, latest) for a song (soundprint.years, kept by its searches within a time: only
    trusted compilations, recordings matched by sound), None when it doesn't know the song or keeps no years yet."""
    try:
        stamp = os.stat(os.path.join(soundprint_data(), soundprint_years.CACHE_FILE)).st_mtime_ns
    except OSError:
        return None
    if SOUND_ENGINE_YEARS["stamp"] != stamp:
        SOUND_ENGINE_YEARS.update(stamp=stamp, years=soundprint_years.load(soundprint_data()))
    years = SOUND_ENGINE_YEARS["years"]
    return years.get(soundprint_years.path_key(path)) if years else None


def resolve_units(paths, recorded=None) -> list[dict]:
    """AI Mix Assist's units for songs, a compilation track's year from the sound engine's years where it has them
    (F52), else looked up in Kodi's library."""
    return mix_assist_library.resolve(paths, execute_jsonrpc, recorded or {}, known_years=sound_engine_year)


def kodi_userdata() -> str:
    return xbmcvfs.translatePath("special://userdata")


def get_mix_reject_size() -> int:
    return max(0, min(20, get_setting_int("mix_reject_size", 0)))


def mix_reject_size_for(meta: dict | None) -> int:
    """The rule for the same artist in a saved mix: no repeat within the reject size it was made with, else the
    setting's. AI Mix Assist keeps to it when it adds or replaces songs, as the suggestion engine did."""
    params = (meta or {}).get("mix_generation_parameters")
    if isinstance(params, dict) and params.get("rejectsize") is not None:
        try:
            return max(0, min(20, int(params["rejectsize"])))
        except (TypeError, ValueError):
            pass
    return get_mix_reject_size()


def get_effective_mix_parameters(size_override: int | None = None) -> dict:
    return {
        "size": max(1, int(size_override or get_playlist_size())),
        "variety": get_mix_variety(),
        "rejectsize": get_mix_reject_size(),
    }


def normalize_mix_parameters(params: dict) -> dict:
    """The parameters of a mix within their ranges. Parameters recorded by older versions may hold MusicIP's own
    (style, filter, sizetype, ...): they stay as recorded, for the mix's information."""
    normalized = dict(params or {})
    normalized["size"] = max(1, min(100, int(normalized.get("size") or get_playlist_size())))
    normalized["variety"] = max(0, min(9, int(normalized.get("variety") or 0)))
    # "Restrict to seed genre" was removed: genre tags are too inconsistent to mean much.
    normalized.pop("mixgenre", None)
    normalized["rejectsize"] = max(0, min(20, int(normalized.get("rejectsize") or 0)))
    return normalized


def compact_mix_generation_parameters(params: dict) -> dict:
    normalized = normalize_mix_parameters(params)
    return {
        "size": int(normalized.get("size") or 0),
        "variety": int(normalized.get("variety") or 0),
        "rejectsize": int(normalized.get("rejectsize") or 0),
    }


def made_by_musicip(params: dict | None) -> bool:
    """Whether recorded mix parameters are MusicIP's (it had a style); mixes made since 2026-10-29 come from the
    sound engine."""
    return isinstance(params, dict) and "style_ui" in params


def remember_mix_generation_parameters(seed: str, size: int, params: dict) -> None:
    try:
        LAST_MIX_GENERATION_PARAMS[mix_cache_key(seed, size)] = compact_mix_generation_parameters(params)
    except Exception:
        pass


def pop_mix_generation_parameters(seed: str, size: int) -> dict:
    try:
        return LAST_MIX_GENERATION_PARAMS.pop(mix_cache_key(seed, size), {})
    except Exception:
        return {}


def dialog_slider_int(default_value: int, heading: str, minimum: int, maximum: int, step: int = 1) -> int | None:
    default_value = max(minimum, min(maximum, int(default_value)))
    try:
        result = xbmcgui.Dialog().slider(
            heading,
            default_value,
            type=getattr(xbmcgui, "SLIDER_CONTROL_TYPE_INT", 1),
            min=minimum,
            delta=step,
            max=maximum,
        )
    except Exception:
        result = dialog_number(default_value, heading, minimum, maximum)

    if result is None:
        return None

    try:
        value = int(round(float(result)))
    except (TypeError, ValueError):
        return None

    if value < minimum or value > maximum:
        return None

    return max(minimum, min(maximum, value))


def dialog_number(default_value: int, heading: str, minimum: int, maximum: int) -> int | None:
    value = xbmcgui.Dialog().numeric(0, heading, str(default_value))
    if value is None or str(value).strip() == "":
        return None

    try:
        parsed = int(str(value).strip())
    except (TypeError, ValueError):
        return None

    return max(minimum, min(maximum, parsed))


def edit_mix_generation_parameter(params: dict, option: int) -> dict:
    updated = normalize_mix_parameters(params)

    if option == 1:
        value = dialog_slider_int(int(updated["size"]), "Mix size in tracks", 1, 100, 1)
        if value is not None:
            updated["size"] = value

    elif option == 2:
        value = dialog_slider_int(int(updated["variety"]), "Variety 0..9", 0, 9, 1)
        if value is not None:
            updated["variety"] = value

    elif option == 3:
        value = dialog_slider_int(int(updated["rejectsize"]), "Do not repeat artist within N tracks (0..20)", 0, 20, 1)
        if value is not None:
            updated["rejectsize"] = value

    return normalize_mix_parameters(updated)


def ask_text(heading: str, default: str = "") -> str | None:
    """Text input; None when cancelled. Dialog().input() returns "" for both cancel and clear, the keyboard
    dialog tells them apart."""
    keyboard = xbmc.Keyboard(default, heading)
    keyboard.doModal()
    if not keyboard.isConfirmed():
        return None
    return str(keyboard.getText() or "")


def confirm_mix_generation(params: dict) -> dict | None:
    current = normalize_mix_parameters(params)

    while True:
        reject_size = int(current.get("rejectsize") or 0)
        reject_label = (
            f"do not repeat artist within {reject_size} tracks"
            if reject_size > 0
            else "disabled"
        )

        choices = [
            "Generate mix",
            f"Size: {int(current.get('size') or 0)} tracks",
            f"Variety: {int(current.get('variety') or 0)}",
            f"Artist repeat: {reject_label}",
        ] + mix_assist_dialog_lines(current)

        choice = xbmcgui.Dialog().select(
            "Generate mix",
            choices,
        )

        if choice < 0:
            return None
        if choice == 0:
            return normalize_mix_parameters(current)
        if choice >= MIX_ASSIST_DIALOG_FIRST:
            current = edit_mix_assist_dialog_choice(current, choice - MIX_ASSIST_DIALOG_FIRST)
            continue

        current = edit_mix_generation_parameter(current, choice)


def parse_args() -> dict[str, str]:
    if len(sys.argv) < 3:
        return {}
    return dict(parse_qsl(sys.argv[2].lstrip("?")))


def get_profile_dir() -> str:
    profile = xbmcvfs.translatePath(ADDON.getAddonInfo("profile"))
    if not xbmcvfs.exists(profile):
        xbmcvfs.mkdirs(profile)
    return profile


def discovery_state_path() -> str:
    return os.path.join(get_profile_dir(), "discovery_mode_state.json")


DISCOVERY_BUFFER_SIZE = 10


def finish_plugin_action(success: bool = True) -> None:
    try:
        if HANDLE >= 0:
            end_directory(HANDLE, succeeded=success, cacheToDisc=False)
    except Exception:
        pass


def get_music_playlist() -> xbmc.PlayList:
    return xbmc.PlayList(xbmc.PLAYLIST_MUSIC)


def discovery_song_label_from_song(song: dict) -> str:
    title = str(song.get("title") or "").strip()
    artist = song.get("artist") or song.get("displayartist") or ""
    if isinstance(artist, list):
        artist = ", ".join(str(item) for item in artist if str(item).strip())
    artist = str(artist or "").strip()

    if artist and title:
        return f"{artist} - {title}"
    return title or path_to_label(str(song.get("file") or ""))


def get_discovery_library_songs() -> list[dict]:
    log_discovery("Discovery mode: UI loading Kodi music library songs for direct playlist start.", xbmc.LOGINFO)
    try:
        result = execute_jsonrpc(
            "AudioLibrary.GetSongs",
            {
                "properties": ["title", "artist", "displayartist", "album", "duration", "file"],
                "sort": {"method": "random"},
            },
        )
    except Exception as exc:
        log_discovery(f"Discovery mode: UI AudioLibrary.GetSongs with random sort failed: {exc}", xbmc.LOGWARNING)
        try:
            result = execute_jsonrpc(
                "AudioLibrary.GetSongs",
                {"properties": ["title", "artist", "displayartist", "album", "duration", "file"]},
            )
        except Exception as exc2:
            log_discovery(f"Discovery mode: UI AudioLibrary.GetSongs fallback failed: {exc2}", xbmc.LOGERROR)
            return []

    songs = result.get("songs") or []
    usable = [song for song in songs if str(song.get("file") or "").strip()]
    log_discovery(f"Discovery mode: UI loaded {len(usable)} usable song(s).", xbmc.LOGINFO)
    return usable


def calculate_discovery_offset(duration: int, excerpt_seconds: int, offset_percent: int) -> int:
    try:
        duration = int(duration or 0)
        excerpt_seconds = int(excerpt_seconds or 0)
        offset_percent = int(offset_percent or 0)
    except Exception:
        return 0

    if duration <= 0:
        return 0

    offset_seconds = int(duration * (offset_percent / 100.0))
    if duration > excerpt_seconds + 2:
        return min(offset_seconds, max(0, duration - excerpt_seconds - 2))
    return 0


def discovery_playlist_item(entry: dict) -> xbmcgui.ListItem:
    label = str(entry.get("label") or path_to_label(str(entry.get("file") or "")))
    item = xbmcgui.ListItem(label=label, offscreen=True)
    try:
        item.setProperty("StartOffset", str(int(entry.get("offset") or 0)))
        item.setProperty("MusicIP.Discovery", "true")
        item.setProperty("MusicIP.DiscoveryFile", str(entry.get("file") or ""))
        item.setProperty("MusicIP.DiscoveryOffset", str(int(entry.get("offset") or 0)))
    except Exception:
        pass
    apply_music_metadata(item, label)
    return item


def build_discovery_queue_from_library(excerpt_seconds: int, offset_percent: int, size: int = DISCOVERY_BUFFER_SIZE) -> list[dict]:
    songs = get_discovery_library_songs()
    if not songs:
        return []

    queue: list[dict] = []
    attempts = 0
    max_attempts = max(50, size * 10)

    while len(queue) < size and attempts < max_attempts:
        attempts += 1
        song = random.choice(songs)
        file_path = str(song.get("file") or "").strip()
        if not file_path:
            continue

        try:
            duration = int(song.get("duration") or 0)
        except Exception:
            duration = 0

        offset = calculate_discovery_offset(duration, excerpt_seconds, offset_percent)
        queue.append({
            "file": file_path,
            "label": discovery_song_label_from_song(song),
            "duration": duration,
            "offset": offset,
            "songid": song.get("songid"),
        })

    log_discovery(f"Discovery mode: UI built direct playlist queue with {len(queue)} item(s).", xbmc.LOGINFO)
    return queue


def start_discovery_playlist_direct(state: dict) -> dict:
    excerpt_seconds = int(state.get("excerpt_seconds") or get_discovery_excerpt_seconds())
    offset_percent = int(state.get("offset_percent") or get_discovery_offset_percent())

    playlist = get_music_playlist()
    try:
        playlist.clear()
        log_discovery("Discovery mode: UI cleared Kodi music playlist.", xbmc.LOGINFO)
    except Exception as exc:
        log_discovery(f"Discovery mode: UI could not clear Kodi music playlist: {exc}", xbmc.LOGWARNING)

    queue = build_discovery_queue_from_library(excerpt_seconds, offset_percent, DISCOVERY_BUFFER_SIZE)
    if not queue:
        state["enabled"] = False
        state["startup_in_progress"] = False
        state["last_error"] = "Discovery playlist could not be filled from Kodi music library."
        save_discovery_state(state)
        notify(state["last_error"], xbmcgui.NOTIFICATION_ERROR)
        log_discovery(f"Discovery mode: {state['last_error']}", xbmc.LOGERROR)
        return state

    for entry in queue:
        try:
            playlist.add(str(entry.get("file") or ""), discovery_playlist_item(entry))
        except Exception as exc:
            log_discovery(f"Discovery mode: UI playlist add failed for {entry.get('file')!r}: {exc}", xbmc.LOGWARNING)

    try:
        playlist_size = playlist.size()
    except Exception:
        playlist_size = -1
    log_discovery(f"Discovery mode: UI playlist prepared. queue={len(queue)}, kodi_playlist_size={playlist_size}.", xbmc.LOGINFO)

    try:
        xbmc.Player().play(playlist)
        log_discovery("Discovery mode: UI called xbmc.Player().play(playlist).", xbmc.LOGINFO)
    except Exception as exc:
        state["enabled"] = False
        state["startup_in_progress"] = False
        state["last_error"] = f"Discovery playlist could not be started: {exc}"
        save_discovery_state(state)
        notify(state["last_error"], xbmcgui.NOTIFICATION_ERROR)
        log_discovery(f"Discovery mode: {state['last_error']}", xbmc.LOGERROR)
        return state

    first = queue[0]
    state.update({
        "enabled": True,
        "startup_in_progress": False,
        "queue": queue,
        "buffer_size": DISCOVERY_BUFFER_SIZE,
        "current_playlist_position": 0,
        "current_song": str(first.get("file") or ""),
        "current_label": str(first.get("label") or path_to_label(str(first.get("file") or ""))),
        "current_started_ts": int(time.time()),
        "current_offset_seconds": int(first.get("offset") or 0),
        "current_duration_seconds": int(first.get("duration") or 0),
        "current_startoffset_requested": bool(int(first.get("offset") or 0) > 0),
        "current_seek_confirmed": False,
        "last_error": "",
    })
    save_discovery_state(state)
    return state


def get_discovery_excerpt_seconds() -> int:
    return excerpt_step(get_setting_int("discovery_excerpt_seconds", 21))


def get_discovery_offset_percent() -> int:
    return max(0, min(90, get_setting_int("discovery_offset_percent", 33)))


def get_discovery_state() -> dict:
    return load_json_file(discovery_state_path())


def save_discovery_state(state: dict) -> None:
    save_json_file(discovery_state_path(), state or {})


def replace_with_mix_mode_menu() -> None:
    """Show the Mix mode screen (Discovery's actions and the saved mixes) after a Discovery action."""
    try:
        xbmc.executebuiltin(
            f"Container.Update({addon_url(action='mix_mode', nonce=new_nonce())},replace)"
        )
    except Exception as exc:
        log_discovery(f"Discovery mode: could not replace container with the Mix mode screen: {exc}", xbmc.LOGWARNING)


def mix_cache_key(seed: str, size: int) -> str:
    payload = f"{seed}\n{size}".encode("utf-8", errors="replace")
    return hashlib.sha1(payload).hexdigest()


def get_audio_library_freshness_cached(max_age: int = 15, allow_query: bool = True) -> dict:
    global AUDIO_LIBRARY_FRESHNESS_CACHE

    now = int(time.time())
    payload = AUDIO_LIBRARY_FRESHNESS_CACHE.get("payload") or {}
    fetched_ts = int(AUDIO_LIBRARY_FRESHNESS_CACHE.get("fetched_ts") or 0)

    if payload and fetched_ts > 0 and now - fetched_ts <= max_age:
        return payload

    if not allow_query:
        return payload

    payload = get_audio_library_freshness()
    AUDIO_LIBRARY_FRESHNESS_CACHE = {
        "fetched_ts": now,
        "payload": payload,
    }
    return payload


def get_cached_audio_library_freshest_ts(allow_query: bool = True) -> int:
    freshness = get_audio_library_freshness_cached(allow_query=allow_query)
    return int((freshness or {}).get("freshest_ts") or 0)


def get_track_metadata_cache_db_path() -> str:
    return os.path.join(get_profile_dir(), "track_metadata_cache.db")


def get_track_metadata_cache_connection() -> sqlite3.Connection:
    connection = sqlite3.connect(get_track_metadata_cache_db_path())
    connection.row_factory = sqlite3.Row
    ensure_track_metadata_cache_schema(connection)
    return connection


def ensure_track_metadata_cache_schema(connection: sqlite3.Connection) -> None:
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS track_metadata_cache (
            path TEXT PRIMARY KEY,
            songid INTEGER DEFAULT 0,
            title TEXT DEFAULT '',
            artist TEXT DEFAULT '',
            album TEXT DEFAULT '',
            genre_json TEXT DEFAULT '[]',
            year INTEGER DEFAULT 0,
            decade TEXT DEFAULT '',
            duration INTEGER DEFAULT 0,
            thumbnail TEXT DEFAULT '',
            fanart TEXT DEFAULT '',
            cached_ts INTEGER DEFAULT 0,
            library_freshest_ts INTEGER DEFAULT 0,
            schema_version INTEGER DEFAULT 1
        )
        """
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_track_metadata_cache_songid "
        "ON track_metadata_cache(songid)"
    )
    connection.commit()


def build_empty_track_metadata(path: str) -> dict[str, object]:
    return {
        "songid": 0,
        "title": path_to_label(path),
        "artist": "",
        "album": "",
        "genre": [],
        "year": 0,
        "decade": "",
        "duration": 0,
        "thumbnail": "",
        "fanart": "",
        "cached_ts": 0,
        "library_freshest_ts": 0,
    }


def normalize_track_metadata_snapshot(
    path: str,
    metadata: dict | None,
    cached_ts: int | None = None,
    library_freshest_ts: int | None = None,
) -> dict[str, object]:
    snapshot = build_empty_track_metadata(path)
    metadata = metadata if isinstance(metadata, dict) else {}

    try:
        snapshot["songid"] = int(metadata.get("songid") or 0)
    except Exception:
        snapshot["songid"] = 0

    title = str(metadata.get("title") or "").strip()
    if title:
        snapshot["title"] = title

    snapshot["artist"] = str(metadata.get("artist") or "").strip()
    snapshot["album"] = str(metadata.get("album") or "").strip()
    snapshot["genre"] = normalize_genres(metadata.get("genre"))
    snapshot["year"] = parse_year(metadata.get("year"))
    snapshot["decade"] = str(metadata.get("decade") or format_decade(snapshot["year"]))
    snapshot["duration"] = parse_duration_seconds(metadata.get("duration"))
    snapshot["thumbnail"] = str(metadata.get("thumbnail") or "").strip()
    snapshot["fanart"] = str(metadata.get("fanart") or "").strip()

    try:
        snapshot["cached_ts"] = int(
            cached_ts
            if cached_ts is not None
            else (metadata.get("cached_ts") or 0)
        )
    except Exception:
        snapshot["cached_ts"] = 0

    try:
        snapshot["library_freshest_ts"] = int(
            library_freshest_ts
            if library_freshest_ts is not None
            else (metadata.get("library_freshest_ts") or 0)
        )
    except Exception:
        snapshot["library_freshest_ts"] = 0

    return snapshot


def track_metadata_snapshot_has_payload(path: str, metadata: dict | None) -> bool:
    if not isinstance(metadata, dict):
        return False

    fallback_title = path_to_label(path)
    title = str(metadata.get("title") or "").strip()

    return bool(
        int(metadata.get("songid") or 0) > 0
        or (title and title != fallback_title)
        or str(metadata.get("artist") or "").strip()
        or str(metadata.get("album") or "").strip()
        or normalize_genres(metadata.get("genre"))
        or parse_year(metadata.get("year")) > 0
        or parse_duration_seconds(metadata.get("duration")) > 0
        or str(metadata.get("thumbnail") or "").strip()
        or str(metadata.get("fanart") or "").strip()
    )

def read_track_metadata_cache(path: str) -> dict[str, object]:
    cache_key = canonical_audio_path(path)
    if not cache_key:
        return {}

    try:
        connection = get_track_metadata_cache_connection()
        try:
            row = connection.execute(
                """
                SELECT path, songid, title, artist, album, genre_json, year, decade,
                       duration, thumbnail, fanart, cached_ts, library_freshest_ts
                FROM track_metadata_cache
                WHERE path = ?
                """,
                (cache_key,),
            ).fetchone()
        finally:
            connection.close()
    except Exception as exc:
        log_general(f"Track metadata cache read failed for {path!r}: {exc}", xbmc.LOGDEBUG)
        return {}

    if row is None:
        return {}

    try:
        genres = json.loads(row["genre_json"] or "[]")
    except Exception:
        genres = []

    snapshot = normalize_track_metadata_snapshot(
        path,
        {
            "songid": row["songid"],
            "title": row["title"],
            "artist": row["artist"],
            "album": row["album"],
            "genre": genres,
            "year": row["year"],
            "decade": row["decade"],
            "duration": row["duration"],
            "thumbnail": row["thumbnail"],
            "fanart": row["fanart"],
            "cached_ts": row["cached_ts"],
            "library_freshest_ts": row["library_freshest_ts"],
        },
    )
    return snapshot if track_metadata_snapshot_has_payload(path, snapshot) else {}


def write_track_metadata_cache(path: str, metadata: dict | None) -> None:
    snapshot = normalize_track_metadata_snapshot(path, metadata)
    if not track_metadata_snapshot_has_payload(path, snapshot):
        return

    cache_key = canonical_audio_path(path)
    if not cache_key:
        return

    try:
        connection = get_track_metadata_cache_connection()
        try:
            connection.execute(
                """
                INSERT INTO track_metadata_cache (
                    path, songid, title, artist, album, genre_json, year, decade,
                    duration, thumbnail, fanart, cached_ts, library_freshest_ts, schema_version
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(path) DO UPDATE SET
                    songid = excluded.songid,
                    title = excluded.title,
                    artist = excluded.artist,
                    album = excluded.album,
                    genre_json = excluded.genre_json,
                    year = excluded.year,
                    decade = excluded.decade,
                    duration = excluded.duration,
                    thumbnail = excluded.thumbnail,
                    fanart = excluded.fanart,
                    cached_ts = excluded.cached_ts,
                    library_freshest_ts = excluded.library_freshest_ts,
                    schema_version = excluded.schema_version
                """,
                (
                    cache_key,
                    int(snapshot.get("songid") or 0),
                    str(snapshot.get("title") or ""),
                    str(snapshot.get("artist") or ""),
                    str(snapshot.get("album") or ""),
                    json.dumps(normalize_genres(snapshot.get("genre")), ensure_ascii=False),
                    int(snapshot.get("year") or 0),
                    str(snapshot.get("decade") or ""),
                    int(snapshot.get("duration") or 0),
                    str(snapshot.get("thumbnail") or ""),
                    str(snapshot.get("fanart") or ""),
                    int(snapshot.get("cached_ts") or 0),
                    int(snapshot.get("library_freshest_ts") or 0),
                    TRACK_METADATA_CACHE_SCHEMA_VERSION,
                ),
            )
            connection.commit()
        finally:
            connection.close()
    except Exception as exc:
        log_general(f"Track metadata cache write failed for {path!r}: {exc}", xbmc.LOGDEBUG)


def build_sidecar_track_metadata_map(meta: dict | None) -> dict[str, dict]:
    meta = meta if isinstance(meta, dict) else {}
    raw = meta.get("track_metadata_by_path")
    if not isinstance(raw, dict):
        return {}

    normalized: dict[str, dict] = {}
    for key, value in raw.items():
        cache_key = canonical_audio_path(str(key or ""))
        if not cache_key or not isinstance(value, dict):
            continue
        snapshot = normalize_track_metadata_snapshot(key, value)
        if track_metadata_snapshot_has_payload(key, snapshot):
            normalized[cache_key] = snapshot

    return normalized


def collect_mix_track_metadata(
    tracks: list[str],
    sidecar_map: dict[str, dict] | None = None,
    allow_live_lookup: bool = True,
    include_player_metadata: bool = True,
) -> list[dict]:
    sidecar_map = sidecar_map if isinstance(sidecar_map, dict) else {}
    metadata_list: list[dict] = []

    for track in tracks:
        cache_key = canonical_audio_path(track)
        sidecar_snapshot = sidecar_map.get(cache_key) if cache_key else None
        metadata_list.append(
            get_track_metadata(
                track,
                sidecar_snapshot=sidecar_snapshot,
                allow_live_lookup=allow_live_lookup,
                include_player_metadata=include_player_metadata,
            )
        )

    return metadata_list


def build_mix_track_metadata_snapshot_map(
    tracks: list[str],
    metadata_list: list[dict] | None,
) -> dict[str, dict]:
    metadata_list = metadata_list if isinstance(metadata_list, list) else []
    snapshot_map: dict[str, dict] = {}

    for index, track in enumerate(tracks):
        cache_key = canonical_audio_path(track)
        if not cache_key:
            continue

        source = metadata_list[index] if index < len(metadata_list) and isinstance(metadata_list[index], dict) else {}
        snapshot = normalize_track_metadata_snapshot(
            track,
            source,
            cached_ts=int(source.get("cached_ts") or int(time.time())) if isinstance(source, dict) else int(time.time()),
            library_freshest_ts=int(source.get("library_freshest_ts") or 0) if isinstance(source, dict) else 0,
        )
        if track_metadata_snapshot_has_payload(track, snapshot):
            snapshot_map[cache_key] = snapshot

    return snapshot_map


def set_mix_track_metadata_snapshot(
    cache_path: str,
    tracks: list[str],
    metadata_list: list[dict] | None,
) -> None:
    if not tracks:
        return

    meta = get_saved_mix_metadata(cache_path, tracks)
    snapshot_map = build_mix_track_metadata_snapshot_map(tracks, metadata_list)

    if not snapshot_map:
        return

    meta["track_count"] = len(tracks)
    meta["track_metadata_by_path"] = snapshot_map
    meta["track_metadata_cached_ts"] = int(time.time())

    freshest_ts = 0
    for item in metadata_list or []:
        try:
            freshest_ts = max(freshest_ts, int(item.get("library_freshest_ts") or 0))
        except Exception:
            pass

    if freshest_ts > 0:
        meta["track_metadata_library_freshest_ts"] = freshest_ts

    save_json_file(mix_meta_path_from_cache_path(cache_path), meta)


def get_metadata_refresh_queue_path() -> str:
    return os.path.join(get_profile_dir(), "metadata_refresh_queue.json")


def load_metadata_refresh_queue() -> dict:
    payload = load_json_file(get_metadata_refresh_queue_path())
    if not isinstance(payload, dict):
        payload = {}
    entries = payload.get("entries")
    if not isinstance(entries, list):
        entries = []
    return {
        "version": 1,
        "updated_ts": int(payload.get("updated_ts") or 0),
        "entries": entries,
    }


def save_metadata_refresh_queue(queue: dict) -> None:
    entries = queue.get("entries") if isinstance(queue, dict) else []
    if not isinstance(entries, list):
        entries = []
    save_json_file(
        get_metadata_refresh_queue_path(),
        {
            "version": 1,
            "updated_ts": int(time.time()),
            "entries": entries,
        },
    )


def track_metadata_needs_background_refresh(
    path: str,
    metadata: dict | None,
    library_freshest_ts: int,
) -> tuple[bool, str]:
    if not track_metadata_snapshot_has_payload(path, metadata):
        return True, "missing"

    if library_freshest_ts <= 0:
        return False, ""

    try:
        metadata_library_ts = int((metadata or {}).get("library_freshest_ts") or 0)
    except Exception:
        metadata_library_ts = 0

    try:
        metadata_cached_ts = int((metadata or {}).get("cached_ts") or 0)
    except Exception:
        metadata_cached_ts = 0

    if metadata_library_ts > 0 and metadata_library_ts < library_freshest_ts:
        return True, "stale"

    if metadata_library_ts <= 0 and metadata_cached_ts > 0 and metadata_cached_ts < library_freshest_ts:
        return True, "stale"

    if metadata_library_ts <= 0 and metadata_cached_ts <= 0:
        return True, "missing_timestamp"

    return False, ""


def enqueue_metadata_refresh_for_tracks(
    tracks: list[str],
    cache_path: str = "",
    metadata_list: list[dict] | None = None,
    reason_context: str = "",
) -> int:
    if not tracks:
        return 0

    metadata_list = metadata_list if isinstance(metadata_list, list) else []
    library_freshest_ts = get_cached_audio_library_freshest_ts(allow_query=True)

    queue = load_metadata_refresh_queue()
    existing_entries = queue.get("entries") if isinstance(queue, dict) else []
    if not isinstance(existing_entries, list):
        existing_entries = []

    entries_by_key: dict[str, dict] = {}
    order: list[str] = []

    for entry in existing_entries:
        if not isinstance(entry, dict):
            continue
        path = str(entry.get("path") or "").strip()
        key = canonical_audio_path(path)
        if not key:
            continue

        cache_paths = entry.get("cache_paths")
        if not isinstance(cache_paths, list):
            cache_paths = []
        entry["cache_paths"] = [str(item) for item in cache_paths if str(item or "").strip()]
        entries_by_key[key] = entry
        order.append(key)

    queued_count = 0
    now = int(time.time())

    for index, track in enumerate(tracks):
        key = canonical_audio_path(track)
        if not key:
            continue

        metadata = metadata_list[index] if index < len(metadata_list) and isinstance(metadata_list[index], dict) else {}
        needs_refresh, reason = track_metadata_needs_background_refresh(track, metadata, library_freshest_ts)
        if not needs_refresh:
            continue

        if key not in entries_by_key:
            entries_by_key[key] = {
                "path": track,
                "cache_paths": [],
                "queued_ts": now,
                "updated_ts": now,
                "attempts": 0,
                "reason": reason,
                "context": reason_context,
            }
            order.append(key)
            queued_count += 1
        else:
            entries_by_key[key]["updated_ts"] = now
            entries_by_key[key]["reason"] = reason or entries_by_key[key].get("reason") or "refresh"
            if reason_context:
                entries_by_key[key]["context"] = reason_context

        if cache_path:
            cache_paths = entries_by_key[key].get("cache_paths")
            if not isinstance(cache_paths, list):
                cache_paths = []
            if cache_path not in cache_paths:
                cache_paths.append(cache_path)
            entries_by_key[key]["cache_paths"] = cache_paths

    if queued_count or cache_path:
        queue["entries"] = [entries_by_key[key] for key in order if key in entries_by_key]
        save_metadata_refresh_queue(queue)

    if queued_count:
        log_general(
            f"Queued {queued_count} track(s) for background metadata refresh "
            f"context={reason_context!r}, cache_path={cache_path!r}.",
            xbmc.LOGINFO,
        )

    return queued_count


def mix_cache_path(seed: str, size: int) -> str:
    return os.path.join(get_profile_dir(), f"mix_{mix_cache_key(seed, size)}.m3u")


def mix_meta_path_from_cache_path(cache_path: str) -> str:
    return f"{cache_path}.json"


def save_json_file(path: str, payload: dict) -> None:
    handle = xbmcvfs.File(path, "w")
    try:
        handle.write(json.dumps(payload, ensure_ascii=False, indent=2))
    finally:
        handle.close()


def load_json_file(path: str) -> dict:
    if not xbmcvfs.exists(path):
        return {}
    handle = xbmcvfs.File(path, "r")
    try:
        payload = handle.read()
    finally:
        handle.close()
    try:
        return json.loads(payload) if payload else {}
    except Exception:
        return {}


# --- The current mix ------------------------------------------------------------------------------------------
# A new mix is the current mix: the first screen shows it as "Current mix". It is listed under "Saved mixes" only
# once the listener saves it (its sidecar has no "unsaved" any more). A new mix replaces the current one, and the
# replaced mix is deleted unless it was saved. A saved mix stays the current mix until the next new mix.

def current_mix_state_path() -> str:
    return os.path.join(get_profile_dir(), "current_mix.json")


def get_current_mix_cache_path() -> str:
    """The current mix's file; "" without one (or when its file was deleted)."""
    cache_path = str(load_json_file(current_mix_state_path()).get("cache_path") or "")
    return cache_path if cache_path and xbmcvfs.exists(cache_path) else ""


def is_mix_saved(meta: dict) -> bool:
    """Whether the listener kept the mix. Mixes from before the current mix have no "unsaved": they were saved."""
    return not meta.get("unsaved")


def new_mix_cache_path(seed: str, size: int) -> str:
    """A file of its own for each new mix, so a new mix from the same song never replaces a saved one."""
    stamp = int(time.time() * 1000)
    while True:
        path = os.path.join(get_profile_dir(), f"mix_{mix_cache_key(seed, size)}_{stamp}.m3u")
        if not xbmcvfs.exists(path):
            return path
        stamp += 1


def create_current_mix(seed: str, size: int, tracks: list[str], track_metadata_list: list[dict] | None = None,
                       refresh_token: str = "") -> str:
    """Store a new mix as the current mix, not saved yet. Returns its file. refresh_token: the nonce of the
    "Refresh mix" URL that made it (see refreshed_mix_cache_path)."""
    previous = get_current_mix_cache_path()
    path = new_mix_cache_path(seed, size)
    payload = "\n".join(tracks)
    handle = xbmcvfs.File(path, "w")
    try:
        handle.write(payload)
    finally:
        handle.close()

    meta = {
        "seed": seed,
        "size": size,
        "track_count": len(tracks),
        "label": path_to_label(seed),
        "updated_ts": int(time.time()),
        "unsaved": True,
    }

    generation_params = pop_mix_generation_parameters(seed, size)
    if generation_params:
        meta["mix_generation_parameters"] = generation_params
        meta["mix_generation_parameters_ts"] = int(time.time())

    if isinstance(track_metadata_list, list) and track_metadata_list:
        meta["track_metadata_by_path"] = build_mix_track_metadata_snapshot_map(tracks, track_metadata_list)
        meta["track_metadata_cached_ts"] = int(time.time())

        freshest_ts = 0
        for item in track_metadata_list:
            try:
                freshest_ts = max(freshest_ts, int(item.get("library_freshest_ts") or 0))
            except Exception:
                pass
        if freshest_ts > 0:
            meta["track_metadata_library_freshest_ts"] = freshest_ts

    save_json_file(mix_meta_path_from_cache_path(path), meta)
    save_json_file(current_mix_state_path(), {"cache_path": path, "refresh_token": refresh_token})
    if previous and previous != path and not is_mix_saved(load_json_file(mix_meta_path_from_cache_path(previous))):
        delete_saved_mix_files(previous)
    record_mix_history(path, "created", seed=mix_track_labels(path, [seed])[0],
                       tracks=len(tracks), parameters=describe_mix_parameters(meta.get("mix_generation_parameters")))
    return path


def clear_current_mix_on_startup() -> int:
    """When Kodi starts there is no current mix: an unsaved mix is deleted (the current one, and any left over
    from before, e.g. when Kodi stopped without a new mix replacing it); a saved one stays under Saved mixes.
    Returns how many unsaved mixes were deleted."""
    save_json_file(current_mix_state_path(), {})
    removed = 0
    for path in glob.glob(os.path.join(get_profile_dir(), "mix_*.m3u")):
        if not is_mix_saved(load_json_file(mix_meta_path_from_cache_path(path))):
            delete_saved_mix_files(path)
            removed += 1
    return removed


def refreshed_mix_cache_path(refresh_token: str) -> str:
    """The current mix if the "Refresh mix" URL with this nonce made it, else "". Kodi runs a folder's URL again
    when it redraws the folder (Container.Refresh, the service's metadata redraw): that must not mix again."""
    state = load_json_file(current_mix_state_path())
    if refresh_token and state.get("refresh_token") == refresh_token:
        return get_current_mix_cache_path()
    return ""


def save_current_mix(cache_path: str, name: str = "") -> str:
    """Keep a mix: from now on it is listed under Saved mixes. name: the listener's name for it ("" or the suggested
    name: none of their own). Returns the name it is listed under."""
    meta = get_saved_mix_metadata(cache_path, load_mix_by_cache_path(cache_path))
    if not is_mix_saved(meta):
        stored = load_json_file(mix_meta_path_from_cache_path(cache_path))
        stored.pop("unsaved", None)
        stored["saved_ts"] = int(time.time())
        name = " ".join(name.split())
        if name and name not in (suggested_mix_name(meta), plain(suggested_mix_name(meta))):
            stored["name"] = name
        save_json_file(mix_meta_path_from_cache_path(cache_path), stored)
        meta = get_saved_mix_metadata(cache_path)
        record_mix_history(cache_path, "saved", name=saved_mix_name(meta))
    return saved_mix_name(meta)


def ask_and_save_mix(cache_path: str) -> str | None:
    """"Save mix": the listener confirms or edits the suggested name. Returns the name it is listed under; None
    when cancelled (the mix stays unsaved)."""
    meta = get_saved_mix_metadata(cache_path, load_mix_by_cache_path(cache_path))
    if is_mix_saved(meta):
        return saved_mix_name(meta)
    name = ask_text("Save mix as", plain(suggested_mix_name(meta)))
    if name is None:
        return None
    return save_current_mix(cache_path, name)


def build_save_mix_action(cache_path: str) -> str:
    return run_plugin_url(action="save_mix", cache_path=cache_path, nonce=new_nonce())


def save_mix_by_cache_path(cache_path: str, tracks: list[str]) -> None:
    payload = "\n".join(tracks)
    handle = xbmcvfs.File(cache_path, "w")
    try:
        handle.write(payload)
    finally:
        handle.close()

    meta = get_saved_mix_metadata(cache_path, tracks)
    original_updated_ts = int(meta.get("updated_ts") or 0)
    meta["track_count"] = len(tracks)
    # Keep updated_ts stable. It is the visible ordering/date-group timestamp.
    # Use modified_ts for repair/edit time instead.
    if original_updated_ts > 0:
        meta["updated_ts"] = original_updated_ts
    else:
        meta["updated_ts"] = int(time.time())
    meta["modified_ts"] = int(time.time())
    save_json_file(mix_meta_path_from_cache_path(cache_path), meta)


def load_mix_by_cache_path(cache_path: str) -> list[str]:
    if not xbmcvfs.exists(cache_path):
        raise MusicIPError("No stored mix found for this song.")

    handle = xbmcvfs.File(cache_path, "r")
    try:
        payload = handle.read()
    finally:
        handle.close()

    return [line.strip() for line in payload.splitlines() if line.strip()]


def saved_mix_order_timestamp(cache_path: str) -> int:
    try:
        tracks = load_mix_by_cache_path(cache_path)
        meta = get_saved_mix_metadata(cache_path, tracks)
        updated_ts = int(meta.get("updated_ts") or 0)
        if updated_ts > 0:
            return updated_ts
    except Exception:
        pass

    try:
        return int(os.path.getmtime(cache_path))
    except Exception:
        return 0


def list_saved_mix_cache_paths() -> list[str]:
    pattern = os.path.join(get_profile_dir(), "mix_*.m3u")
    paths = [path for path in glob.glob(pattern)
             if os.path.isfile(path) and is_mix_saved(load_json_file(mix_meta_path_from_cache_path(path)))]

    # Do not sort by the M3U file modification time here.
    # Auto-repair and More/Less like this rewrite the M3U and therefore change
    # its filesystem mtime. The visible saved-mix order should remain based on
    # the original saved timestamp in the sidecar metadata. The current mix is listed once it is saved.
    paths.sort(key=lambda p: (saved_mix_order_timestamp(p), os.path.basename(p)), reverse=True)
    return paths


def infer_saved_mix_metadata(cache_path: str, tracks: list[str]) -> dict:
    seed = tracks[0] if tracks else ""
    try:
        modified_ts = int(os.path.getmtime(cache_path))
    except Exception:
        modified_ts = 0
    return {
        "seed": seed,
        "size": len(tracks),
        "track_count": len(tracks),
        "label": path_to_label(seed) if seed else os.path.basename(cache_path),
        "updated_ts": modified_ts,
        "cache_path": cache_path,
    }


def get_saved_mix_metadata(cache_path: str, tracks: list[str] | None = None) -> dict:
    meta = load_json_file(mix_meta_path_from_cache_path(cache_path))
    if tracks is None:
        tracks = load_mix_by_cache_path(cache_path)
    inferred = infer_saved_mix_metadata(cache_path, tracks)
    merged = dict(inferred)
    merged.update({k: v for k, v in meta.items() if v not in ("", None)})
    merged["cache_path"] = cache_path
    if not merged.get("track_count"):
        merged["track_count"] = len(tracks)
    if not merged.get("label"):
        merged["label"] = path_to_label(merged.get("seed", "")) or os.path.basename(cache_path)
    return merged


def problem_marker_label(label: str) -> str:
    return f"[B][COLOR red]![/COLOR][/B] {label}"


def get_consistency_status(meta: dict) -> dict:
    value = meta.get("consistency")
    if isinstance(value, dict):
        return value
    return {}


def is_mix_inconsistent(meta: dict) -> bool:
    return str(get_consistency_status(meta).get("status") or "").lower() == "inconsistent"


def get_consistency_label(meta: dict) -> str:
    consistency = get_consistency_status(meta)
    status = str(consistency.get("status") or "").strip().lower()

    if status == "ok":
        return "OK"

    if status == "inconsistent":
        missing = int(consistency.get("missing_files") or 0)
        if missing == 1:
            return "Inconsistent: 1 missing"
        if missing > 1:
            return f"Inconsistent: {missing} missing"
        return "Inconsistent"

    return ""


def track_file_exists(path: str) -> bool:
    value = str(path or "").strip()
    if not value:
        return False

    try:
        return bool(xbmcvfs.exists(value))
    except Exception:
        return False


def missing_signature(missing: list[dict]) -> str:
    payload = [
        {
            "index": int(item.get("index") or 0),
            "path": str(item.get("path") or ""),
        }
        for item in missing
    ]
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return hashlib.sha1(encoded).hexdigest()


def build_consistency_payload(old_consistency: dict, tracks: list[str], missing: list[dict]) -> dict:
    now = int(time.time())
    checked_tracks = len(tracks)

    if not missing:
        return {
            "status": "ok",
            "checked_ts": now,
            "checked_tracks": checked_tracks,
            "missing_files": 0,
            "missing": [],
            "missing_signature": "",
        }

    signature = missing_signature(missing)
    old_status = str(old_consistency.get("status") or "").lower()
    old_signature = str(old_consistency.get("missing_signature") or "")
    old_first = int(old_consistency.get("first_inconsistent_ts") or 0)
    old_changed = int(old_consistency.get("last_inconsistency_change_ts") or 0)

    first_inconsistent_ts = old_first if old_status == "inconsistent" and old_first > 0 else now
    last_inconsistency_change_ts = old_changed or first_inconsistent_ts
    if old_status != "inconsistent" or old_signature != signature:
        last_inconsistency_change_ts = now

    previous_missing = {}
    for item in old_consistency.get("missing") or []:
        path = str(item.get("path") or "")
        if path:
            previous_missing[path] = int(item.get("first_missing_ts") or first_inconsistent_ts)

    enriched_missing: list[dict] = []
    for item in missing:
        path = str(item.get("path") or "")
        enriched_missing.append({
            "index": int(item.get("index") or 0),
            "path": path,
            "first_missing_ts": previous_missing.get(path, now),
        })

    return {
        "status": "inconsistent",
        "checked_ts": now,
        "checked_tracks": checked_tracks,
        "missing_files": len(enriched_missing),
        "missing": enriched_missing,
        "missing_signature": signature,
        "first_inconsistent_ts": first_inconsistent_ts,
        "last_inconsistency_change_ts": last_inconsistency_change_ts,
    }


def set_mix_consistency_metadata(cache_path: str, tracks: list[str], consistency: dict) -> None:
    meta = get_saved_mix_metadata(cache_path, tracks)
    meta["track_count"] = len(tracks)
    meta["consistency"] = consistency
    save_json_file(mix_meta_path_from_cache_path(cache_path), meta)


def analyze_mix_consistency(cache_path: str) -> dict:
    tracks = load_mix_by_cache_path(cache_path)
    meta = get_saved_mix_metadata(cache_path, tracks)
    old_consistency = meta.get("consistency") if isinstance(meta.get("consistency"), dict) else {}
    missing: list[dict] = []

    for index, track in enumerate(tracks):
        if track_file_exists(track):
            continue

        missing.append({
            "index": index,
            "path": track,
        })

    consistency = build_consistency_payload(old_consistency, tracks, missing)
    set_mix_consistency_metadata(cache_path, tracks, consistency)
    return consistency


def is_track_missing(path: str) -> bool:
    return not track_file_exists(path)


def parse_kodi_datetime(value: object) -> int:
    text = str(value or "").strip()
    if not text:
        return 0

    # Expected Kodi examples:
    #   2026-05-08 22:16:17
    #   2026-05-08T22:16:17Z
    #   2026-05-08
    #
    # Use [0-9] explicitly to avoid backslash escaping issues in embedded regex strings.
    match = re.search(
        r"([0-9]{4})-([0-9]{2})-([0-9]{2})(?:[ T]([0-9]{2}):([0-9]{2})(?::([0-9]{2}))?)?",
        text,
    )
    if not match:
        log_checks(f"Library freshness: could not parse Kodi datetime value {text!r}")
        return 0

    try:
        year = int(match.group(1))
        month = int(match.group(2))
        day = int(match.group(3))
        hour = int(match.group(4) or 0)
        minute = int(match.group(5) or 0)
        second = int(match.group(6) or 0)
        parsed = datetime.datetime(
            year,
            month,
            day,
            hour,
            minute,
            second,
            tzinfo=datetime.timezone.utc,
        )
        timestamp = int(parsed.timestamp())
        log_checks(f"Library freshness: parsed Kodi datetime {text!r} as timestamp {timestamp}")
        return timestamp
    except Exception as exc:
        log_checks(f"Library freshness: failed to convert Kodi datetime {text!r}: {exc}")
        return 0


def format_ts_for_display(value: int) -> str:
    ts = int(value or 0)
    if ts <= 0:
        return "unknown"
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts))


def get_audio_library_freshness() -> dict:
    properties = [
        "librarylastupdated",
        "librarylastcleaned",
        "songslastadded",
        "songsmodified",
    ]

    try:
        result = execute_jsonrpc(
            "AudioLibrary.GetProperties",
            {"properties": properties},
        )
    except Exception as exc:
        log_checks(f"Library freshness: could not read Kodi audio library properties: {exc}")
        return {
            "properties": {},
            "timestamps": {},
            "freshest_ts": 0,
            "freshest_property": "",
        }

    timestamps = {}
    for key in properties:
        timestamps[key] = parse_kodi_datetime(result.get(key))
        log_checks(
            f"Library freshness: Kodi library property {key}="
            f"{str(result.get(key) or '')!r}, parsed_ts={timestamps[key]}"
        )

    freshest_property = ""
    freshest_ts = 0
    for key, value in timestamps.items():
        if value > freshest_ts:
            freshest_ts = value
            freshest_property = key

    return {
        "properties": {key: result.get(key, "") for key in properties},
        "timestamps": timestamps,
        "freshest_ts": freshest_ts,
        "freshest_property": freshest_property,
    }


def find_missing_paths_still_in_library(paths: list[str]) -> list[str]:
    """The missing files that the Kodi music library still lists. Raises MusicIPError if Kodi cannot be queried."""
    still_listed: list[str] = []
    for path in paths:
        filename, _directory = split_full_path(path)
        if not filename:
            continue
        result = execute_jsonrpc(
            "AudioLibrary.GetSongs",
            {
                "properties": ["file"],
                "filter": {"field": "filename", "operator": "is", "value": filename},
            },
        )
        if find_song_by_file(result.get("songs") or [], path) is not None:
            still_listed.append(path)
    return still_listed


def expand_music_source_path(path: str) -> list[str]:
    # A source with several folders is reported as multipath://<url-encoded path>/<url-encoded path>/
    if path.startswith("multipath://"):
        return [unquote(part) for part in path[len("multipath://"):].split("/") if part]
    return [path] if path else []


def get_music_source_paths() -> list[str]:
    """Folders of Kodi's music sources. Raises MusicIPError if Kodi cannot be queried."""
    result = execute_jsonrpc("Files.GetSources", {"media": "music"})
    paths: list[str] = []
    for source in result.get("sources") or []:
        paths.extend(expand_music_source_path(str(source.get("file") or "").strip()))
    return paths


def music_source_exists(source: str) -> bool:
    folder = source if source.endswith(("/", "\\")) else source + ("/" if "://" in source else os.sep)
    try:
        return bool(xbmcvfs.exists(folder))
    except Exception:
        return False


def find_covering_music_source(path: str, sources: list[str]) -> str:
    key = canonical_audio_path(path)
    best = ""
    for source in sources:
        source_key = canonical_audio_path(source)
        if source_key and (key == source_key or key.startswith(source_key + "/")):
            if len(source_key) > len(canonical_audio_path(best)):
                best = source
    return best


def check_music_sources_for_missing_files(paths: list[str]) -> dict:
    """Can Kodi's music sources still add or update the missing files?

    unavailable_sources: sources that covered a missing file but no longer exist (folders reorganized,
    drive or share offline); the library cannot pick up the moved files there until the sources are fixed.
    outside_sources: missing files that no configured source covers. Only informational, because that is
    also the normal state after an obsolete source has been removed.
    """
    sources = get_music_source_paths()
    unavailable: list[str] = []
    outside: list[str] = []
    for path in paths:
        source = find_covering_music_source(path, sources)
        if not source:
            outside.append(path)
        elif source not in unavailable and not music_source_exists(source):
            unavailable.append(source)
    return {"sources": sources, "unavailable_sources": unavailable, "outside_sources": outside}


MISSING_FILE_SEARCH_SKIP_FOLDERS = {
    "$recycle.bin", "recycler", "system volume information", "@eadir", "#recycle", ".trash", ".trashes",
}
MISSING_FILE_SEARCH_MAX_SECONDS = 60
MISSING_FILE_SEARCH_MAX_FOLDERS = 100000
MISSING_FILE_SEARCH_MAX_AGE_SECONDS = 24 * 3600


def split_source_volume(path: str) -> tuple[str, list[str], str]:
    """(volume, folder names below it, separator) of a source folder; volume "" if it cannot be searched."""
    value = str(path or "").strip()
    if "://" in value:
        scheme, rest = value.split("://", 1)
        parts = [part for part in rest.split("/") if part]
        if scheme.lower() not in ("smb", "nfs") or len(parts) < 2:
            return "", [], "/"
        return f"{scheme}://{parts[0]}/{parts[1]}/", parts[2:], "/"
    if re.match(r"^[A-Za-z]:[\\/]", value):
        return value[:2] + "\\", [part for part in re.split(r"[\\/]", value[3:]) if part], "\\"
    if value.startswith("/"):
        parts = [part for part in value.split("/") if part]
        return (f"/{parts[0]}/", parts[1:], "/") if parts else ("", [], "/")
    return "", [], "/"


def get_virtual_library_roots(sources: list[str]) -> list[str]:
    """One root per disk, share or root folder: the deepest folder that contains all of its music sources.

    If a source itself is that folder (for example the only source on a disk), the root is one level higher,
    so folders next to it are searched too.
    """
    groups: dict[str, list[tuple[str, list[str], str]]] = {}
    for source in sources:
        volume, parts, separator = split_source_volume(source)
        if volume:
            groups.setdefault(volume.casefold(), []).append((volume, parts, separator))

    roots: list[str] = []
    for entries in groups.values():
        volume, common, separator = entries[0]
        for _volume, parts, _separator in entries[1:]:
            length = 0
            while length < min(len(common), len(parts)) and common[length].casefold() == parts[length].casefold():
                length += 1
            common = common[:length]
        if any(len(parts) == len(common) for _volume, parts, _separator in entries):
            common = common[:-1]
        roots.append(volume + "".join(part + separator for part in common))
    return roots


def is_inside_music_source(path: str, source_keys: list[str]) -> bool:
    key = canonical_audio_path(path)
    return any(key == source_key or key.startswith(source_key + "/") for source_key in source_keys)


def music_source_has_library_content(source: str) -> bool:
    """Has this music source been scanned into the library? Configured sources can be left unscanned."""
    try:
        result = execute_jsonrpc(
            "AudioLibrary.GetSongs",
            {
                "properties": [],
                "limits": {"start": 0, "end": 1},
                "filter": {"field": "path", "operator": "startswith", "value": source},
            },
        )
    except Exception:
        return True  # Unknown: treat it as part of the library, as before.
    return bool(result.get("songs")) or int((result.get("limits") or {}).get("total") or 0) > 0


def search_missing_files_outside_sources(missing_paths: list[str], sources: list[str]) -> dict:
    """Look for missing files below the virtual library roots, outside the music library.

    Folders inside music sources that have been scanned into the library are skipped: the library already
    covers them. Music sources without library content (never scanned) are searched like other folders.

    found_outside_sources: files outside every music source; only reported to the user, since some folders
    are left out of the library on purpose.
    found_in_unscanned_sources: files inside a configured source that was never scanned into the library;
    unscanned_sources lists those sources, which the user can be offered to scan.

    A file matches when its name and its folder name both match the missing file, which keeps moved albums
    and rejects unrelated files with common names.
    """
    wanted: dict[tuple[str, str], list[str]] = {}
    for missing in missing_paths:
        filename, directory = split_full_path(missing)
        folder_name = split_full_path(directory)[0]
        if filename and folder_name:
            wanted.setdefault((folder_name.casefold(), filename.casefold()), []).append(missing)

    library_sources = [source for source in sources if music_source_has_library_content(source)]
    unscanned_sources = [source for source in sources if source not in library_sources]
    library_keys = [key for key in (canonical_audio_path(source) for source in library_sources) if key]
    roots = get_virtual_library_roots(sources)
    found: dict[str, str] = {}
    started = time.time()
    folders_searched = 0
    complete = True
    pending = list(roots)

    while pending and len(found) < len(missing_paths):
        if time.time() - started > MISSING_FILE_SEARCH_MAX_SECONDS or folders_searched >= MISSING_FILE_SEARCH_MAX_FOLDERS:
            complete = False
            break
        folder = pending.pop()
        if is_inside_music_source(folder, library_keys):
            continue
        try:
            directories, files = xbmcvfs.listdir(folder)
        except Exception:
            continue
        folders_searched += 1
        folder_name = split_full_path(folder)[0].casefold()
        for name in files:
            for missing in wanted.get((folder_name, str(name).casefold()), []):
                found.setdefault(missing, folder + name)
        separator = "/" if folder.endswith("/") else "\\"
        for name in directories:
            name = str(name)
            if name.casefold() in MISSING_FILE_SEARCH_SKIP_FOLDERS or name.startswith((".", "$")):
                continue
            pending.append(folder + name + separator)

    outside: dict[str, str] = {}
    in_unscanned: dict[str, str] = {}
    found_unscanned_sources: list[str] = []
    for missing, location in found.items():
        source = find_covering_music_source(location, unscanned_sources)
        if source:
            in_unscanned[missing] = location
            if source not in found_unscanned_sources:
                found_unscanned_sources.append(source)
        else:
            outside[missing] = location

    return {
        "checked_ts": int(time.time()),
        "roots": roots,
        "found_outside_sources": outside,
        "found_in_unscanned_sources": in_unscanned,
        "unscanned_sources": sorted(found_unscanned_sources),
        "complete": complete,
        "folders_searched": folders_searched,
    }


def missing_file_search_is_current(search: object, consistency: dict) -> bool:
    # An unfinished search (time limit) also counts, so a huge disk is not searched again on every check.
    if not isinstance(search, dict):
        return False
    if str(search.get("signature") or "") != str(consistency.get("missing_signature") or ""):
        return False
    return int(time.time()) - int(search.get("checked_ts") or 0) < MISSING_FILE_SEARCH_MAX_AGE_SECONDS


def repair_readiness_action_label(readiness: dict) -> str:
    if str(readiness.get("status") or "") == "update_sources_before_repair":
        return "Check music sources before repair"
    if str(readiness.get("status") or "") == "scan_source_before_repair":
        return "Scan music source before repair"
    return "Update library before repair"


def evaluate_repair_readiness(consistency: dict, search: dict | None = None) -> dict:
    """Repair is ready once Kodi's music sources are available and the library no longer lists any of
    the mix's missing files.

    A source that no longer exists cannot provide the moved files. A missing file found (by the service's
    disk search) in a music source that was never scanned into the library cannot reach the library until
    that source is scanned. A library that still lists a missing file has not caught up with the move or
    deletion yet, so its repair candidates cannot be trusted.
    Shared by the plugin and the service.
    """
    consistency = consistency if isinstance(consistency, dict) else {}
    now = int(time.time())

    if str(consistency.get("status") or "").lower() != "inconsistent":
        return {"status": "not_needed", "reason": "Mix is not inconsistent.", "checked_ts": now}

    missing_paths = [
        str(item.get("path") or "")
        for item in consistency.get("missing") or []
        if isinstance(item, dict) and str(item.get("path") or "").strip()
    ]
    readiness = {
        "status": "update_library_before_repair",
        "reason": "",
        "checked_ts": now,
        "first_inconsistent_ts": int(consistency.get("first_inconsistent_ts") or 0),
        "last_inconsistency_change_ts": int(consistency.get("last_inconsistency_change_ts") or 0),
        "missing_files": len(missing_paths),
        "still_listed": [],
    }

    if not missing_paths:
        readiness["reason"] = "No missing files are recorded yet. Run the consistency check again."
        return readiness

    try:
        source_check = check_music_sources_for_missing_files(missing_paths)
    except Exception:
        source_check = None  # Sources could not be read; the library check below still applies.

    readiness["sources_checked"] = source_check is not None
    if source_check is not None:
        readiness["unavailable_sources"] = source_check["unavailable_sources"]
        readiness["outside_sources"] = source_check["outside_sources"]
        if not source_check["sources"]:
            readiness["status"] = "update_sources_before_repair"
            readiness["reason"] = "Kodi has no music sources, so the library cannot add the missing files. Add a music source."
            return readiness
        if source_check["unavailable_sources"]:
            readiness["status"] = "update_sources_before_repair"
            readiness["reason"] = (
                f"Kodi music source(s) no longer available: {', '.join(source_check['unavailable_sources'])}. "
                "Update the music sources to the new folder structure (or reconnect the drive), then update the library."
            )
            return readiness

    unscanned = unscanned_sources_holding_missing_files(consistency, search, missing_paths)
    if unscanned:
        found = search.get("found_in_unscanned_sources") or {}
        readiness["status"] = "scan_source_before_repair"
        readiness["unscanned_sources"] = unscanned
        readiness["found_in_unscanned_sources"] = {old: new for old, new in found.items() if old in missing_paths}
        readiness["reason"] = (
            f"{len(readiness['found_in_unscanned_sources'])} missing file(s) were found in music source(s) that are "
            f"not scanned into the library: {', '.join(unscanned)}. Scan the source into the library."
        )
        return readiness

    try:
        still_listed = find_missing_paths_still_in_library(missing_paths)
    except Exception as exc:
        readiness["reason"] = f"Kodi music library could not be queried: {exc}"
        return readiness

    readiness["still_listed"] = still_listed
    if still_listed:
        readiness["reason"] = (
            f"Kodi music library still lists {len(still_listed)} of {len(missing_paths)} missing file(s). "
            "Update and clean the library."
        )
    else:
        readiness["status"] = "ready"
        readiness["reason"] = "Kodi music library no longer lists the missing files."
        outside = len(readiness.get("outside_sources") or [])
        if outside:
            readiness["reason"] += f" {outside} of them were outside all Kodi music sources."
    return readiness


def unscanned_sources_holding_missing_files(consistency: dict, search: object, missing_paths: list[str]) -> list[str]:
    """Never-scanned music sources in which the disk search found this mix's missing files, still unscanned."""
    if not isinstance(search, dict):
        return []
    if str(search.get("signature") or "") != str(consistency.get("missing_signature") or ""):
        return []
    found = search.get("found_in_unscanned_sources") if isinstance(search.get("found_in_unscanned_sources"), dict) else {}
    if not any(old in missing_paths for old in found):
        return []
    return [
        str(source)
        for source in search.get("unscanned_sources") or []
        if not music_source_has_library_content(str(source))
    ]


def get_mix_repair_readiness(meta: dict) -> dict:
    readiness = evaluate_repair_readiness(get_consistency_status(meta), meta.get("missing_file_search"))
    log_repair_readiness(readiness, str(meta.get("label") or meta.get("cache_path") or ""))
    return readiness


def format_repair_readiness_log(readiness: dict, mix_label: str = "") -> str:
    status = str(readiness.get("status") or "")
    target = f" for {mix_label!r}" if mix_label else ""
    availability = "available" if status == "ready" else "not available"
    details = f"status={status}, reason={readiness.get('reason') or ''!r}"
    if "still_listed" in readiness:
        details += (
            f", missing_files={readiness.get('missing_files')}"
            f", still_listed_by_kodi={len(readiness.get('still_listed') or [])}"
        )
    if readiness.get("sources_checked") is False:
        details += ", music_sources=unreadable"
    elif "unavailable_sources" in readiness:
        details += (
            f", unavailable_sources={len(readiness.get('unavailable_sources') or [])}"
            f", outside_sources={len(readiness.get('outside_sources') or [])}"
        )
    if readiness.get("unscanned_sources"):
        details += f", unscanned_sources={readiness.get('unscanned_sources')!r}"
    return f"Repair readiness: repair {availability}{target}; {details}"


def log_repair_readiness(readiness: dict, mix_label: str = "") -> None:
    log_checks(format_repair_readiness_log(readiness, mix_label))


def update_mix_repair_readiness_metadata(cache_path: str, tracks: list[str], meta: dict) -> dict:
    readiness = get_mix_repair_readiness(meta)
    updated_meta = dict(meta)
    updated_meta["track_count"] = len(tracks)
    updated_meta["repair_readiness"] = readiness
    save_json_file(mix_meta_path_from_cache_path(cache_path), updated_meta)
    return readiness


def get_or_update_mix_repair_readiness(cache_path: str, tracks: list[str], meta: dict) -> dict:
    # Repair readiness depends on the Kodi library, which can change outside the
    # add-on while Kodi keeps running. Recalculate it whenever an inconsistent mix
    # is rendered, so the context menu reflects a recent scan or clean immediately.
    return update_mix_repair_readiness_metadata(cache_path, tracks, meta)


def is_repair_ready(readiness: dict) -> bool:
    return str(readiness.get("status") or "").lower() == "ready"


def build_repair_readiness_message(readiness: dict) -> str:
    reason = str(readiness.get("reason") or "")
    still_listed = [str(path) for path in readiness.get("still_listed") or []]

    lines = [
        reason or "Kodi music library should be updated before repair.",
        "",
        f"First inconsistency: {format_ts_for_display(int(readiness.get('first_inconsistent_ts') or 0))}",
        f"Latest inconsistency change: {format_ts_for_display(int(readiness.get('last_inconsistency_change_ts') or 0))}",
        f"Missing files: {int(readiness.get('missing_files') or 0)}",
    ]
    unavailable_sources = [str(source) for source in readiness.get("unavailable_sources") or []]
    if unavailable_sources:
        lines.extend(["", "Kodi music sources that no longer exist:"])
        lines.extend(f"- {source}" for source in unavailable_sources)
    outside = len(readiness.get("outside_sources") or [])
    if outside:
        lines.extend(["", f"Missing files outside all Kodi music sources: {outside}"])
    if still_listed:
        lines.extend(["", "Still listed by the Kodi music library:"])
        lines.extend(f"- {path}" for path in still_listed[:10])
        if len(still_listed) > 10:
            lines.append(f"- ... and {len(still_listed) - 10} more")

    unscanned = [str(source) for source in readiness.get("unscanned_sources") or []]
    if unscanned:
        lines.extend(["", "Found in music sources that are not scanned into the library:"])
        found = readiness.get("found_in_unscanned_sources") or {}
        lines.extend(f"- {location}" for location in list(found.values())[:10])
        if len(found) > 10:
            lines.append(f"- ... and {len(found) - 10} more")

    if str(readiness.get("status") or "") == "scan_source_before_repair":
        advice = "Scan these music sources into the library, then try repair again:\n" + "\n".join(
            f"- {source}" for source in unscanned
        )
    elif str(readiness.get("status") or "") == "update_sources_before_repair":
        advice = (
            "Update the Kodi music sources to match the folder structure on disk, "
            "then update and clean the library, then try repair again."
        )
    else:
        advice = "Update and clean the Kodi music library so it no longer lists these files, then try repair again."
    lines.extend(["", advice])
    return "\n".join(lines)


def show_update_library_before_repair(cache_path: str) -> None:
    tracks = load_mix_by_cache_path(cache_path)
    meta = get_saved_mix_metadata(cache_path, tracks)
    readiness = update_mix_repair_readiness_metadata(cache_path, tracks, meta)

    if is_repair_ready(readiness):
        xbmcgui.Dialog().ok(
            "Repair is now available",
            "The Kodi music library no longer lists the missing files.\n\n"
            "Close this dialog and reopen the context menu. "
            "Auto-repair this mix should now be available.",
        )
        return

    if str(readiness.get("status") or "") == "scan_source_before_repair":
        offer_to_scan_unscanned_sources(readiness)
        return

    if str(readiness.get("status") or "") == "update_sources_before_repair":
        # Scanning cannot help until the sources match the folders on disk.
        xbmcgui.Dialog().ok(repair_readiness_action_label(readiness), build_repair_readiness_message(readiness))
        return

    choice = xbmcgui.Dialog().select(
        "Update library before repair",
        [
            "Show details only",
            "Run Kodi music library scan",
            "Run Kodi music library cleanup",
            "Run scan, then cleanup",
        ],
    )

    if choice == 1:
        run_audio_library_maintenance("scan")
    elif choice == 2:
        run_audio_library_maintenance("clean")
    elif choice == 3:
        run_audio_library_maintenance("scan_clean")
    elif choice < 0:
        return

    xbmcgui.Dialog().ok("Update library before repair", build_repair_readiness_message(readiness))


def offer_to_scan_unscanned_sources(readiness: dict) -> bool:
    """Ask whether to scan the never-scanned sources that hold missing files; start the scan on yes."""
    sources = [str(source) for source in readiness.get("unscanned_sources") or []]
    if not sources:
        return False
    found = readiness.get("found_in_unscanned_sources") or {}
    message = (
        f"{len(found)} missing track(s) of this mix were found in music source(s) that are set up in Kodi "
        "but not scanned into the music library:\n"
        + "\n".join(f"- {source}" for source in sources)
        + "\n\nScan them into the library now?"
    )
    if not xbmcgui.Dialog().yesno("Scan music source before repair", message):
        return False
    for source in sources:
        execute_jsonrpc("AudioLibrary.Scan", {"directory": source})
    notify(f"Kodi music library scan started for {', '.join(sources)}.")
    return True


def ensure_repair_ready(cache_path: str) -> None:
    tracks = load_mix_by_cache_path(cache_path)
    meta = get_saved_mix_metadata(cache_path, tracks)
    readiness = update_mix_repair_readiness_metadata(cache_path, tracks, meta)
    if not is_repair_ready(readiness):
        raise MusicIPError(f"{repair_readiness_action_label(readiness)}.")


def suggested_mix_name(meta: dict) -> str:
    """The name "Save mix" suggests: the AI's (with "Name mixes and stations" on), else the seed song's."""
    ai_name = str(get_mix_assist_section(meta).get("ai_name") or "").strip() if mix_naming_enabled() else ""
    return ai_name or meta.get("label") or path_to_label(meta.get("seed", ""))


def saved_mix_name(meta: dict) -> str:
    """The mix's name (see mix_name), else the seed song's."""
    return mix_name(meta) or meta.get("label") or path_to_label(meta.get("seed", ""))


def format_saved_mix_label(meta: dict) -> str:
    label = saved_mix_name(meta)
    track_count = int(meta.get("track_count") or 0)
    if track_count > 0:
        return f"{label} ({track_count} tracks)"
    return label or "Stored mix"

def format_calendar_date(ts: int) -> str:
    if ts <= 0:
        return "Unknown date"
    return time.strftime("%Y-%m-%d", time.localtime(ts))


def build_saved_date_browse_url(date_key: str) -> str:
    return addon_url(action="saved_mixes_by_date", date=date_key, nonce=new_nonce())


def group_saved_mixes_by_date(cache_paths: list[str]) -> list[tuple[str, list[str]]]:
    grouped: dict[str, list[str]] = {}
    for cache_path in cache_paths:
        try:
            tracks = load_mix_by_cache_path(cache_path)
            meta = get_saved_mix_metadata(cache_path, tracks)
            updated_ts = int(meta.get("updated_ts") or 0)
        except Exception:
            updated_ts = 0
        date_key = format_calendar_date(updated_ts)
        grouped.setdefault(date_key, []).append(cache_path)

    def sort_key(item: tuple[str, list[str]]) -> tuple[int, str]:
        key = item[0]
        if key == "Unknown date":
            return (1, key)
        return (0, key)

    items = sorted(grouped.items(), key=sort_key, reverse=True)
    return items


def build_cleanup_date_action(date_key: str, include_older: bool = False) -> str:
    cleanup_url = addon_url(
        action="cleanup_saved_mixes",
        date=date_key,
        older="1" if include_older else "0",
        nonce=new_nonce(),
    )
    return f"RunPlugin({cleanup_url})"


def build_cleanup_saved_mix_action(cache_path: str) -> str:
    cleanup_url = addon_url(
        action="cleanup_saved_mix",
        cache_path=cache_path,
        nonce=new_nonce(),
    )
    return f"RunPlugin({cleanup_url})"


def build_check_mix_action(cache_path: str) -> str:
    check_url = addon_url(
        action="check_mix_consistency",
        cache_path=cache_path,
        nonce=new_nonce(),
    )
    return f"RunPlugin({check_url})"


def build_repair_mix_action(cache_path: str) -> str:
    repair_url = addon_url(
        action="repair_mix",
        cache_path=cache_path,
        nonce=new_nonce(),
    )
    return f"RunPlugin({repair_url})"


def build_update_library_before_repair_action(cache_path: str) -> str:
    update_url = addon_url(
        action="update_library_before_repair",
        cache_path=cache_path,
        nonce=new_nonce(),
    )
    return f"RunPlugin({update_url})"


def delete_saved_mix_files(cache_path: str) -> None:
    try:
        xbmcvfs.delete(cache_path)
    except Exception:
        pass
    meta_path = mix_meta_path_from_cache_path(cache_path)
    try:
        xbmcvfs.delete(meta_path)
    except Exception:
        pass
    remove_old_mix_collages(cache_path, keep=[])  # and its cover collages


def cleanup_saved_mixes_for_date(date_key: str, include_older: bool = False) -> int:
    grouped = group_saved_mixes_by_date(list_saved_mix_cache_paths())
    removed = 0
    for group_date, cache_paths in grouped:
        match = False
        if include_older:
            if group_date == "Unknown date":
                match = False
            else:
                match = group_date <= date_key
        else:
            match = group_date == date_key

        if not match:
            continue

        for cache_path in cache_paths:
            delete_saved_mix_files(cache_path)
            removed += 1

    return removed

def get_current_seed_song() -> str:
    player = xbmc.Player()

    if not player.isPlayingAudio():
        raise MusicIPError("No audio is currently playing.")

    try:
        playing_file = player.getMusicInfoTag().getURL()
    except Exception as exc:
        raise MusicIPError("Kodi did not provide a playable filename.") from exc

    seed_song = (playing_file or "").strip()
    if not seed_song:
        raise MusicIPError("Could not determine the current song path.")

    return seed_song


def normalize_track_identity(path: str) -> str:
    return (path or "").replace("\\", "/").strip()


def prepend_seed_track(seed_song: str, tracks: list[str]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()

    for track in [seed_song] + list(tracks):
        cleaned = (track or "").strip()
        normalized = normalize_track_identity(cleaned)
        if not normalized or normalized in seen:
            continue
        seen.add(normalized)
        result.append(cleaned)

    return result


def fetch_sound_mix(seed_song: str, size: int, params: dict, progress=None, leave_out=()) -> list[str]:
    """The sound engine's mix for a seed: the songs nearest to it by sound, each song once, with the mix's variety
    and its rule for artists (no artist repeat within the reject size), none of leave_out (a station's songs)."""
    window, variety = int(params.get("rejectsize") or 0), int(params.get("variety") or 0)
    years = tuple(params["years"]) if params.get("years") else None
    leave_out = list(leave_out)
    if progress:
        progress(15, "Looking for songs that sound alike")
    log_mixing(f"Sound engine mix request: seed {seed_song!r}, size {size}, "
               + (f"no artist repeat within {window} song(s)" if window else "artists may repeat")
               + f", variety {variety}"
               + (f", only songs of the years {years[0]}-{years[1]}" if years else "")
               + (f", leaving out {len(leave_out)} song(s) the station has had." if leave_out else "."))
    started = time.time()
    try:
        # Never another edition of the seed or of a song left out (F62): to the listener it is the same song.
        answer = soundprint.neighbours(soundprint_data(), kodi_userdata(), seed_song, size, window, variety,
                                       leave_out=leave_out, years=years, distinct_recordings=True)
    except soundprint.SoundprintError as exc:
        log_mixing(f"Sound engine mix for {seed_song!r} failed ({exc.kind}) after {time.time() - started:.1f} s: "
                   f"{exc}", xbmc.LOGWARNING if exc.kind == soundprint.NOT_ANALYSED else xbmc.LOGERROR)
        if exc.kind == soundprint.NOT_ANALYSED:
            raise MusicIPError(f"The sound engine returned an empty mix. {exc}") from exc
        if exc.kind == soundprint.NOT_SET_UP:
            raise MusicIPError(f"{exc} {SOUND_ENGINE_SETUP_HINT}") from exc
        raise MusicIPError(str(exc)) from exc
    songs = answer["songs"]
    left_out = answer.get("left_out") or {}
    artist, title = (list(answer.get("seed_details") or []) + ["", ""])[:2]
    reach = int(answer.get("reach") or 0)
    log_mixing(f"Sound engine answered in {time.time() - started:.1f} s (search {answer.get('seconds', 0)} s; the "
               f"seed's sound print {answer.get('seed_vector', '')}; {int(answer.get('analysed') or 0):,} song(s) "
               f"analysed; "
               + f"variety {variety}: drawn from the nearest {reach:,}"
               + (f" the station hasn't had ({left_out.get('listed', 0):,} of its songs left out first)" if leave_out
                  else "")
               + (f", within the years {left_out['years'][0]}-{left_out['years'][1]} "
                  f"({left_out.get('outside_years', 0):,} song(s) of other years left out first"
                  + (", the window widened to hold enough songs" if list(left_out["years"]) != list(years) else "")
                  + ")" if years and left_out.get("years") else "")
               + ", the nearer the likelier; "
               + f"left out on the way: {left_out.get('artist', 0)} for an artist played too recently, "
               f"{left_out.get('same_song', 0)} the same song again, "
               f"{left_out.get('same_recording', 0)} the same recording as the seed, a song of the mix or one left out "
               f"(another edition, F62)"
               + (f", {left_out.get('uncertain_passed', 0)} of uncertain year beyond a quarter of the mix "
                  f"({left_out.get('uncertain', 0)} taken)" if years and "uncertain" in left_out else "")
               + f") with {len(songs)} song(s) for {seed_song!r} "
               f"({artist} - {title}):"
               + "".join(f"\n  {number}. {song['path']} (similarity {song['similarity']:.3f}"
                         + (f", rank {int(song['rank']):,}" if song.get("rank") else "")
                         + f", {song.get('artist', '')} - {song.get('title', '')})"
                         for number, song in enumerate(songs, start=1)))
    return prepend_seed_track(seed_song, [song["path"] for song in songs])


SOUND_ENGINE_SETUP_HINT = "Set it up in Settings > Advanced > Set up the sound engine."


def fetch_mix(seed_song: str, size: int, mix_params: dict | None = None, progress=None, leave_out=()) -> list[str]:
    """The mix for a seed, from the sound engine. progress(percent, text), if given, is told about each step;
    leave_out: songs (paths or identities) the mix leaves out, a station's songs."""
    params = mix_params or get_effective_mix_parameters(size_override=size)
    return fetch_sound_mix(seed_song, size, params, progress, leave_out)


def fetch_mix_with_defaults(seed_song: str, size: int, progress=None) -> list[str]:
    params = get_effective_mix_parameters(size_override=size)
    remember_mix_generation_parameters(seed_song, size, params)
    return fetch_mix(seed_song, size, mix_params=params, progress=progress)


def fetch_mix_confirmed(seed_song: str, size: int) -> list[str]:
    params = get_effective_mix_parameters(size_override=size)
    params = confirm_mix_generation(params)
    if params is None:
        raise MusicIPError("Mix generation cancelled.")

    remember_mix_generation_parameters(seed_song, size, params)
    remember_mix_assist_choices(mix_cache_key(seed_song, size), params)
    with BackgroundProgress("Creating a mix") as progress:
        return fetch_mix(seed_song, int(params.get("size") or size), mix_params=params, progress=progress)


def path_to_label(path: str) -> str:
    base = os.path.basename(path.rstrip("/\\"))
    title, _ext = os.path.splitext(base)
    return title if title else base if base else path


def new_nonce() -> str:
    return str(int(time.time() * 1000))


def build_focus_token(focus_index: int = -1) -> str:
    if focus_index < 0:
        return ""

    return new_nonce()


def build_browse_url(
    seed: str,
    size: int,
    refresh: bool = False,
    focus_index: int = -1,
    focus_token: str = "",
) -> str:
    query = {
        "action": "browse_mix",
        "seed": seed,
        "size": str(size),
        "nonce": new_nonce(),
    }
    if refresh:
        query["refresh"] = "1"
    if focus_index >= 0:
        query["focus_index"] = str(focus_index)
        query["focus_token"] = focus_token or build_focus_token(focus_index)
    return addon_url(**query)


def build_saved_browse_url(
    cache_path: str,
    refresh: bool = False,
    focus_index: int = -1,
    focus_token: str = "",
) -> str:
    query = {
        "action": "browse_saved_mix",
        "cache_path": cache_path,
        "nonce": new_nonce(),
    }
    if refresh:
        query["refresh"] = "1"
    if focus_index >= 0:
        query["focus_index"] = str(focus_index)
        query["focus_token"] = focus_token or build_focus_token(focus_index)
    return addon_url(**query)


def build_saved_mixes_url() -> str:
    return addon_url(action="saved_mixes", nonce=new_nonce())


def build_refresh_action(seed: str, size: int, cache_path: str = "") -> str:
    if cache_path:
        return f"Container.Update({build_saved_browse_url(cache_path, refresh=True)},replace)"
    return f"Container.Update({build_browse_url(seed, size, refresh=True)},replace)"


def build_remove_action(seed: str, size: int, index: int, path: str, cache_path: str = "") -> str:
    remove_url = addon_url(
        action="remove_track",
        seed=seed,
        size=str(size),
        index=str(index),
        path=path,
        cache_path=cache_path,
        nonce=new_nonce(),
    )
    return f"RunPlugin({remove_url})"


def build_more_like_this_action(seed: str, size: int, index: int, path: str, cache_path: str = "") -> str:
    more_url = addon_url(
        action="more_like_this",
        seed=seed,
        size=str(size),
        index=str(index),
        path=path,
        cache_path=cache_path,
        nonce=new_nonce(),
    )
    return f"RunPlugin({more_url})"


def build_less_like_this_action(seed: str, size: int, index: int, path: str, cache_path: str = "") -> str:
    less_url = addon_url(
        action="less_like_this",
        seed=seed,
        size=str(size),
        index=str(index),
        path=path,
        cache_path=cache_path,
        nonce=new_nonce(),
    )
    return f"RunPlugin({less_url})"


def remove_track_from_mix(seed: str, size: int, index: int, path: str, cache_path: str = "") -> str:
    target_cache_path = cache_path or mix_cache_path(seed, size)
    tracks = load_mix_by_cache_path(target_cache_path)
    if not tracks:
        raise MusicIPError("Stored mix is already empty.")

    removed_path = ""

    if 0 <= index < len(tracks):
        if not path or tracks[index] == path:
            removed_path = tracks.pop(index)

    if not removed_path and path:
        for pos, track in enumerate(tracks):
            if track == path:
                removed_path = tracks.pop(pos)
                break

    if not removed_path:
        raise MusicIPError("Could not remove the selected item from the stored mix.")

    payload = "\n".join(tracks)
    handle = xbmcvfs.File(target_cache_path, "w")
    try:
        handle.write(payload)
    finally:
        handle.close()

    meta = get_saved_mix_metadata(target_cache_path, tracks)
    meta["track_count"] = len(tracks)
    meta["updated_ts"] = int(time.time())
    save_json_file(mix_meta_path_from_cache_path(target_cache_path), meta)
    record_mix_history(target_cache_path, "removed", track=mix_track_labels(target_cache_path, [removed_path])[0])
    return removed_path



def get_more_like_this_target_size() -> int:
    return max(1, round(get_playlist_size() * 0.20))


def refresh_mix_container(url: str) -> None:
    xbmc.executebuiltin(f"Container.Update({url},replace)")


def focus_state_path() -> str:
    return os.path.join(get_profile_dir(), "focus_state.json")


def was_focus_token_already_applied(focus_token: str) -> bool:
    if not focus_token:
        return True

    state = load_json_file(focus_state_path())
    return str(state.get("last_focus_token") or "") == focus_token


def mark_focus_token_applied(focus_token: str) -> None:
    if not focus_token:
        return

    state = load_json_file(focus_state_path())
    state["last_focus_token"] = focus_token
    state["last_focus_ts"] = int(time.time())
    save_json_file(focus_state_path(), state)


def apply_pending_focus(focus_index: int = -1, focus_token: str = "") -> None:
    if focus_index < 0:
        return

    if was_focus_token_already_applied(focus_token):
        return

    mark_focus_token_applied(focus_token)

    try:
        xbmc.sleep(250)

        for _ in range(max(0, focus_index)):
            xbmc.executebuiltin("Action(Down)")
            xbmc.sleep(25)
    except Exception:
        pass


def find_track_position(tracks: list[str], index: int, path: str) -> int:
    if 0 <= index < len(tracks):
        if not path or tracks[index] == path:
            return index

    normalized_path = normalize_track_identity(path)
    if normalized_path:
        for pos, track in enumerate(tracks):
            if normalize_track_identity(track) == normalized_path:
                return pos

    if 0 <= index < len(tracks):
        return index

    return len(tracks) - 1


def insert_more_like_this_into_mix(seed: str, size: int, index: int, path: str, cache_path: str = "",
                                   report: dict | None = None, progress=None) -> int:
    """Insert tracks like the selected one after it. AI Mix Assist (if on) checks them against the selected song
    first; `report` receives how many were skipped or may not fit."""
    if not path:
        raise MusicIPError("No seed track was supplied for More like this.")

    target_cache_path = cache_path or mix_cache_path(seed, size)
    source_tracks = load_mix_by_cache_path(target_cache_path)
    if not source_tracks:
        raise MusicIPError("Stored mix is empty.")

    insert_after = find_track_position(source_tracks, index, path)
    if insert_after < 0:
        raise MusicIPError("Could not locate the selected track in the source mix.")

    target_count = get_more_like_this_target_size()
    checking = mix_assist_for_more_like_this() and \
        not mix_checks_off(get_saved_mix_metadata(target_cache_path, source_tracks))
    request_size = mix_assist.MUSICIP_MAX_MIX if checking else get_playlist_size()
    submix_tracks = fetch_mix_with_defaults(path, request_size, progress=progress)
    existing = {
        normalize_track_identity(track)
        for track in source_tracks
        if normalize_track_identity(track)
    }

    new_tracks: list[str] = []
    for track in submix_tracks:
        cleaned = (track or "").strip()
        normalized = normalize_track_identity(cleaned)
        if not cleaned or not normalized or normalized in existing:
            continue

        existing.add(normalized)
        new_tracks.append(cleaned)

        if not checking and len(new_tracks) >= target_count:
            break

    insert_at = insert_after + 1
    result = None
    if new_tracks and checking:
        result = check_more_like_this(target_cache_path, source_tracks, insert_after, new_tracks, target_count,
                                      progress=progress)
    new_tracks = result["chosen"] if result else new_tracks[:target_count]

    if not new_tracks:
        if result and result["not_fitting"]:
            raise MusicIPError("None of the suggested tracks passes the checks.")
        raise MusicIPError("No new tracks found for this song.")

    updated_tracks = source_tracks[:insert_at] + new_tracks + source_tracks[insert_at:]
    save_mix_by_cache_path(target_cache_path, updated_tracks)
    song = mix_track_labels(target_cache_path, [path])[0]
    skipped = [{"track": entry["label"], "reason": entry["reason"]} for entry in (result or {}).get("not_fitting") or []]
    record_mix_history(target_cache_path, "more_like_this", song=song,
                       added=mix_track_labels(target_cache_path, new_tracks), skipped=skipped)
    note = f"Added by More like this for {song}" + (", checked" if result else "")
    record_track_origins(target_cache_path, new_tracks, "more_like_this", [note] * len(new_tracks))
    if report is not None and skipped:
        report["skipped"] = len(skipped)
    return len(new_tracks)


def more_like_this_message(inserted: int, report: dict) -> str:
    message = f"Inserted {inserted} track(s)."
    if report.get("skipped"):
        message += f" The checks skipped {report['skipped']} that didn't fit (see the mix history)."
    return message



def remove_less_like_this_from_mix(seed: str, size: int, index: int, path: str, cache_path: str = "",
                                   progress=None) -> int:
    if not path:
        raise MusicIPError("No seed track was supplied for Less like this.")

    target_cache_path = cache_path or mix_cache_path(seed, size)
    source_tracks = load_mix_by_cache_path(target_cache_path)
    if not source_tracks:
        raise MusicIPError("Stored mix is empty.")

    selected_position = find_track_position(source_tracks, index, path)
    if selected_position < 0:
        raise MusicIPError("Could not locate the selected track in the source mix.")

    target_count = get_more_like_this_target_size()
    submix_request_size = max(1, get_playlist_size() * 2)
    submix_tracks = fetch_mix_with_defaults(path, submix_request_size, progress=progress)
    selected_seed_identity = normalize_track_identity(path)

    removable_matches: set[str] = set()
    if selected_seed_identity:
        removable_matches.add(selected_seed_identity)

    for track in submix_tracks:
        normalized = normalize_track_identity((track or "").strip())
        if normalized:
            removable_matches.add(normalized)

    if not removable_matches:
        raise MusicIPError("No matching tracks found for this song.")

    removed = 0
    removed_tracks: list[str] = []
    updated_tracks: list[str] = []

    for pos, track in enumerate(source_tracks):
        normalized = normalize_track_identity(track)

        if pos == selected_position:
            removed += 1
            removed_tracks.append(track)
            continue

        if normalized in removable_matches and removed < target_count:
            removed += 1
            removed_tracks.append(track)
            continue

        updated_tracks.append(track)

    if removed <= 0:
        raise MusicIPError("No matching tracks from the source mix could be removed.")

    save_mix_by_cache_path(target_cache_path, updated_tracks)
    record_mix_history(target_cache_path, "less_like_this", song=mix_track_labels(target_cache_path, [path])[0],
                       removed=mix_track_labels(target_cache_path, removed_tracks))
    return removed


def is_addon_mix_container_active() -> bool:
    try:
        plugin_name = (xbmc.getInfoLabel("Container.PluginName") or "").strip()
        folder_path = (xbmc.getInfoLabel("Container.FolderPath") or "").strip()
    except Exception:
        return False

    if plugin_name == ADDON_ID:
        return True

    return folder_path.startswith(f"plugin://{ADDON_ID}/")


def ensure_remove_allowed_from_addon_container() -> None:
    if not is_addon_mix_container_active():
        raise MusicIPError(f"Remove from mix is only available inside the {ADDON_NAME} add-on.")


def get_current_music_tag() -> object | None:
    try:
        player = xbmc.Player()
        if not player.isPlayingAudio():
            return None
        return player.getMusicInfoTag()
    except Exception:
        return None


def get_current_player_metadata(path: str | None = None) -> dict[str, str]:
    music_tag = get_current_music_tag()
    if music_tag is None:
        return {}

    try:
        current_path = (music_tag.getURL() or '').strip()
    except Exception:
        current_path = ''

    if path and current_path and current_path != path:
        return {}

    data: dict[str, str] = {}

    try:
        title = (music_tag.getTitle() or '').strip()
        if title:
            data['title'] = title
    except Exception:
        pass

    try:
        artist = (music_tag.getArtist() or '').strip()
        if artist:
            data['artist'] = artist
    except Exception:
        pass

    try:
        album = (music_tag.getAlbum() or '').strip()
        if album:
            data['album'] = album
    except Exception:
        pass

    try:
        year = parse_year(music_tag.getYear())
        if year > 0:
            data['year'] = year
    except Exception:
        pass

    try:
        genres = normalize_genres(music_tag.getGenres())
        if genres:
            data['genre'] = genres
    except Exception:
        try:
            genres = normalize_genres(music_tag.getGenre())
            if genres:
                data['genre'] = genres
        except Exception:
            pass

    try:
        duration = parse_duration_seconds(music_tag.getDuration())
        if duration > 0:
            data['duration'] = duration
    except Exception:
        pass

    return data


def execute_jsonrpc(method: str, params: dict | None = None) -> dict:
    payload = {
        'jsonrpc': '2.0',
        'id': 1,
        'method': method,
    }
    if params:
        payload['params'] = params

    raw = xbmc.executeJSONRPC(json.dumps(payload))
    response = json.loads(raw)
    if 'error' in response:
        raise MusicIPError(f"Kodi JSON-RPC error for {method}: {response['error']}")
    return response.get('result', {})


def run_audio_library_maintenance(mode: str) -> None:
    if mode == "scan":
        execute_jsonrpc("AudioLibrary.Scan")
        notify("Kodi music library scan started.")
    elif mode == "clean":
        execute_jsonrpc("AudioLibrary.Clean")
        notify("Kodi music library cleanup started.")
    elif mode == "scan_clean":
        execute_jsonrpc("AudioLibrary.Scan")
        execute_jsonrpc("AudioLibrary.Clean")
        notify("Kodi music library scan and cleanup started.")
    else:
        notify("No library action selected.", xbmcgui.NOTIFICATION_WARNING)


def split_full_path(path: str) -> tuple[str, str]:
    value = (path or '').strip().rstrip('/\\')
    if not value:
        return '', ''

    slash_pos = max(value.rfind('/'), value.rfind('\\'))
    if slash_pos < 0:
        return value, ''

    return value[slash_pos + 1 :], value[:slash_pos]


def build_path_candidates(directory: str) -> list[str]:
    raw = (directory or '').strip().rstrip('/\\')
    if not raw:
        return []

    candidates: list[str] = []

    def add(candidate: str) -> None:
        candidate = candidate.strip()
        if candidate and candidate not in candidates:
            candidates.append(candidate)

    add(raw)
    normalized = raw.replace('\\', '/')
    add(normalized)

    if '://' in normalized:
        add(normalized + '/')
    else:
        add(raw + os.sep)
        add(normalized + '/')
        if '\\' in raw:
            add(raw + '\\')

    return candidates


def canonical_audio_path(path: str) -> str:
    value = (path or "").strip()
    value = unquote(value)
    value = unicodedata.normalize("NFC", value)
    value = value.replace("\\", "/")

    if "://" in value:
        scheme, rest = value.split("://", 1)
        while "//" in rest:
            rest = rest.replace("//", "/")
        value = f"{scheme.lower()}://{rest}"
    else:
        while "//" in value:
            value = value.replace("//", "/")

    return value.rstrip("/").casefold()


def basename_key(path: str) -> str:
    value = canonical_audio_path(path)
    slash_pos = value.rfind("/")
    return value[slash_pos + 1:] if slash_pos >= 0 else value


def tail_key(path: str, segments: int = 3) -> str:
    value = canonical_audio_path(path)
    parts = [part for part in value.split("/") if part]
    if not parts:
        return ""
    return "/".join(parts[-segments:])


def find_song_by_file(songs: list[dict], path: str) -> dict | None:
    target = canonical_audio_path(path)

    for song in songs:
        song_file = canonical_audio_path(str(song.get("file") or ""))
        if song_file == target:
            return song

    return None


def find_song_by_file_relaxed(songs: list[dict], path: str) -> dict | None:
    matched_song = find_song_by_file(songs, path)
    if matched_song is not None:
        return matched_song

    target_base = basename_key(path)
    basename_matches = [
        song for song in songs
        if basename_key(str(song.get("file") or "")) == target_base
    ]
    if len(basename_matches) == 1:
        return basename_matches[0]

    target_tail = tail_key(path, segments=3)
    suffix_matches: list[dict] = []
    for song in songs:
        song_file = canonical_audio_path(str(song.get("file") or ""))
        if target_tail and song_file.endswith(target_tail):
            suffix_matches.append(song)

    if len(suffix_matches) == 1:
        return suffix_matches[0]

    return None


def log_library_candidates(path: str, songs: list[dict]) -> None:
    log_general(f"MusicIP path: {path!r}", xbmc.LOGDEBUG)
    log_general(f"Canonical MusicIP path: {canonical_audio_path(path)!r}", xbmc.LOGDEBUG)
    for song in songs:
        file_value = str(song.get("file") or "")
        log_general(f"Kodi candidate file: {file_value!r}", xbmc.LOGDEBUG)
        log_general(f"Kodi candidate canonical: {canonical_audio_path(file_value)!r}", xbmc.LOGDEBUG)


def get_unique_song_candidates(songs: list[dict]) -> list[dict]:
    seen: set[str] = set()
    result: list[dict] = []

    for song in songs:
        file_value = str(song.get("file") or "").strip()
        key = canonical_audio_path(file_value)
        if not file_value or not key or key in seen:
            continue

        seen.add(key)
        result.append(song)

    return result


def strip_audio_extension(value: str) -> str:
    return re.sub(r"\.(mp3|flac|m4a|mp4|aac|ogg|opus|wav|aiff|ape|wma)$", "", value or "", flags=re.IGNORECASE).strip()


def normalize_repair_text(value: object) -> str:
    text = first_non_empty_text(value)
    text = unicodedata.normalize("NFC", text)
    text = unquote(text)
    text = strip_audio_extension(text)
    text = text.casefold()
    text = re.sub(r"[\[\(]\s*(19|20)\d{2}\s*[\]\)]\s*$", " ", text)
    text = re.sub(r"\b(19|20)\d{2}\b\s*$", " ", text)
    text = re.sub(r"^\s*\d{1,3}\s*[\.\-_\)]\s*", " ", text)
    text = re.sub(r"[_]+", " ", text)
    text = re.sub(r"[^\w]+", " ", text, flags=re.UNICODE)
    text = re.sub(r"\s+", " ", text).strip()
    return text


REPAIR_BROAD_TERMS = {"music", "modernrock", "rock", "compilations", "various artists"}


def repair_match_key(value: object) -> str:
    # Comparison only: "Motörhead" equals "Motorhead". Kodi queries keep the diacritics.
    text = unicodedata.normalize("NFKD", normalize_repair_text(value))
    return "".join(char for char in text if not unicodedata.combining(char))


def add_unique_text(values: list[str], value: object) -> None:
    text = normalize_repair_text(value)
    if text and len(text) >= 3 and text not in values:
        values.append(text)


def extract_year_hint(value: str) -> int:
    match = re.search(r"[\[\(]?\b((?:19|20)\d{2})\b[\]\)]?", value or "")
    if not match:
        return 0
    try:
        return int(match.group(1))
    except (TypeError, ValueError):
        return 0


def split_leading_track_number(stem: str) -> tuple[int, int, str, str]:
    """
    Split a leading track number off a filename stem.

    Returns (track_number, possible_track_number, stem_without_number, ambiguous_stem).
    "03 - Title", "3. Title", "03 Title" and "1-03 Title" carry a reliable track number.
    An unpadded number followed only by a space ("12 Title") may also be part of the
    title ("99 Luftballons"), so it is only reported as possible_track_number and the
    unstripped stem is returned as ambiguous_stem.
    """
    text = (stem or "").strip()

    match = re.match(r"^\d{1,2}-(\d{2,3})\s*[\.\-_\)]?\s+(\S.*)$", text)
    if match:
        return int(match.group(1)), 0, match.group(2).strip(), ""

    match = re.match(r"^(\d{1,3})\s*[\.\-_\)]\s*(.*)$", text)
    if match:
        return int(match.group(1)), 0, match.group(2).strip(), ""

    match = re.match(r"^(\d{1,3})\s+(\S.*)$", text)
    if match:
        if match.group(1).startswith("0"):
            return int(match.group(1)), 0, match.group(2).strip(), ""
        return 0, int(match.group(1)), match.group(2).strip(), text

    return 0, 0, text, ""


def split_artist_title_hints(stem: str) -> list[tuple[str, str]]:
    result: list[tuple[str, str]] = []
    parts = re.split(r"\s+[-–—]\s+", stem or "", maxsplit=1)
    if len(parts) != 2:
        return result

    left = normalize_repair_text(parts[0])
    right = normalize_repair_text(parts[1])
    if left and right:
        result.append((left, right))
        result.append((right, left))

    return result


def directory_hint_values(directory: str) -> list[str]:
    value = canonical_audio_path(directory)
    parts = [part for part in value.split("/") if part]
    result: list[str] = []

    for part in parts[-4:]:
        # "#genre" folders are library categories, not artist or album names.
        if part.startswith("#"):
            continue
        cleaned = re.sub(r"[\[\(]?\b(19|20)\d{2}\b[\]\)]?", " ", part)
        if normalize_repair_text(cleaned) in REPAIR_BROAD_TERMS:
            continue
        add_unique_text(result, cleaned)

    return result


def parse_structured_filename_hints(stem: str) -> dict:
    parts = [part.strip() for part in re.split(r"\s+[-–—]\s+", stem or "") if part.strip()]
    result = {"artist": "", "album": "", "title": "", "track_number": 0}

    # Common pattern: Artist - Album - 12 - Title
    if len(parts) >= 4 and re.fullmatch(r"\d{1,3}", parts[-2]):
        result["artist"] = normalize_repair_text(parts[0])
        result["album"] = normalize_repair_text(" - ".join(parts[1:-2]))
        result["track_number"] = int(parts[-2])
        result["title"] = normalize_repair_text(parts[-1])
        return result

    # Also accept: Artist - Album - 12 Title
    if len(parts) >= 3:
        match = re.match(r"^\s*(\d{1,3})\s+(.+)$", parts[-1])
        if match:
            result["artist"] = normalize_repair_text(parts[0])
            result["album"] = normalize_repair_text(" - ".join(parts[1:-1]))
            result["track_number"] = int(match.group(1))
            result["title"] = normalize_repair_text(match.group(2))
            return result

    return result


def repair_tokens(value: object) -> set[str]:
    return {token for token in normalize_repair_text(value).split() if len(token) >= 2}


def is_strong_text_match(expected: str, actual: str) -> bool:
    expected_norm = repair_match_key(expected)
    actual_norm = repair_match_key(actual)
    if not expected_norm or not actual_norm:
        return False
    if expected_norm == actual_norm:
        return True

    expected_tokens = repair_tokens(expected_norm)
    actual_tokens = repair_tokens(actual_norm)
    if not expected_tokens or not actual_tokens:
        return False

    overlap = expected_tokens & actual_tokens
    if len(overlap) < 2:
        return False

    coverage_actual = len(overlap) / max(1, len(actual_tokens))
    coverage_expected = len(overlap) / max(1, len(expected_tokens))
    return coverage_actual >= 0.80 and coverage_expected >= 0.60


def build_repair_hints(old_path: str) -> dict:
    filename, directory = split_full_path(old_path)
    stem = strip_audio_extension(filename)
    filename_track, possible_track, stem_no_track, ambiguous_stem = split_leading_track_number(stem)
    stem_no_year = re.sub(r"[\[\(]?\b(19|20)\d{2}\b[\]\)]?\s*$", "", stem_no_track).strip()

    structured = parse_structured_filename_hints(stem_no_year)

    possible_titles: list[str] = []
    possible_artists: list[str] = []
    possible_albums: list[str] = []
    search_terms: list[str] = []

    if structured.get("title"):
        add_unique_text(possible_titles, structured.get("title"))
        add_unique_text(search_terms, structured.get("title"))
    if structured.get("artist"):
        add_unique_text(possible_artists, structured.get("artist"))
        add_unique_text(search_terms, structured.get("artist"))
    if structured.get("album"):
        add_unique_text(possible_albums, structured.get("album"))
        add_unique_text(search_terms, structured.get("album"))

    if not structured.get("title"):
        add_unique_text(possible_titles, stem_no_year)
        add_unique_text(possible_titles, stem_no_track)
        add_unique_text(search_terms, stem_no_year)
        add_unique_text(search_terms, stem_no_track)
        if ambiguous_stem:
            add_unique_text(possible_titles, ambiguous_stem)
            add_unique_text(search_terms, ambiguous_stem)

        pairs = split_artist_title_hints(stem_no_year)
        for possible_artist, possible_title in pairs:
            add_unique_text(possible_artists, possible_artist)
            add_unique_text(possible_titles, possible_title)
            add_unique_text(search_terms, possible_artist)
            add_unique_text(search_terms, possible_title)

    folder_hints = directory_hint_values(directory)
    for hint in folder_hints:
        add_unique_text(search_terms, hint)

    year = extract_year_hint(stem) or extract_year_hint(directory)
    track_number = int(structured.get("track_number") or 0) or filename_track

    return {
        "old_path": old_path,
        "filename": filename,
        "stem": stem,
        "track_number": track_number,
        "possible_track_number": 0 if track_number else possible_track,
        "year": year,
        "possible_titles": possible_titles,
        "possible_artists": possible_artists,
        "possible_albums": possible_albums,
        "folder_hints": folder_hints,
        "search_terms": search_terms[:8],
    }


def audio_library_get_songs_with_metadata_properties(params: dict, context: str) -> list[dict]:
    request_params = dict(params or {})
    request_params["properties"] = SONG_METADATA_PROPERTIES

    try:
        result = execute_jsonrpc("AudioLibrary.GetSongs", request_params)
        return result.get("songs") or []
    except Exception as exc:
        log_general(f"{context}: metadata lookup failed with full properties: {exc}", xbmc.LOGDEBUG)

    safe_params = dict(params or {})
    safe_params["properties"] = SONG_METADATA_SAFE_PROPERTIES

    try:
        result = execute_jsonrpc("AudioLibrary.GetSongs", safe_params)
        songs = result.get("songs") or []
        log_general(f"{context}: metadata lookup retried with safe properties; returned {len(songs)} song(s).", xbmc.LOGDEBUG)
        return songs
    except Exception as exc:
        log_general(f"{context}: metadata lookup failed with safe properties: {exc}", xbmc.LOGDEBUG)
        return []


def query_library_songs_contains(field: str, value: str) -> list[dict]:
    term = (value or "").strip()
    if not term:
        return []

    return audio_library_get_songs_with_metadata_properties(
        {
            "filter": {"field": field, "operator": "contains", "value": term},
        },
        f"Auto-repair fallback {field} contains {term!r}",
    )

def collect_fallback_repair_candidates(hints: dict) -> list[dict]:
    raw_candidates: list[dict] = []
    seen_queries: set[tuple[str, str]] = set()

    def run_query(field: str, value: str) -> None:
        normalized_value = normalize_repair_text(value)
        if len(normalized_value) < 3:
            return
        if normalized_value in REPAIR_BROAD_TERMS:
            log_checks(f"Auto-repair fallback: skipping broad query term {normalized_value!r}")
            return

        query_key = (field, normalized_value)
        if query_key in seen_queries:
            return

        seen_queries.add(query_key)
        log_checks(f"Auto-repair fallback: query {field} contains {normalized_value!r}")
        result = query_library_songs_contains(field, normalized_value)
        log_checks(f"Auto-repair fallback: query returned {len(result)} candidate(s).")
        raw_candidates.extend(result)

    for term in hints.get("search_terms") or []:
        run_query("title", term)
        run_query("filename", term)

    for title in hints.get("possible_titles") or []:
        run_query("title", title)

    for artist in hints.get("possible_artists") or []:
        run_query("artist", artist)

    for folder_hint in hints.get("folder_hints") or []:
        # Folder hints are weak evidence only. Query album, never artist.
        run_query("album", folder_hint)

    unique_candidates = get_unique_song_candidates(raw_candidates)
    log_checks(
        f"Auto-repair fallback: collected {len(raw_candidates)} raw candidate(s), "
        f"{len(unique_candidates)} unique candidate(s)."
    )
    return unique_candidates


def candidate_artist_values(song: dict) -> list[str]:
    values: list[str] = []
    for key in ("artist", "displayartist", "albumartist"):
        value = song.get(key)
        if isinstance(value, list):
            for item in value:
                add_unique_text(values, item)
        else:
            add_unique_text(values, value)
    return values


def candidate_file_stem(song: dict) -> str:
    return normalize_repair_text(path_to_label(str(song.get("file") or "")))


def score_repair_candidate(song: dict, hints: dict) -> tuple[int, list[str], bool]:
    score = 0
    reasons: list[str] = []
    strong_title_match = False
    strong_track_mismatch = False

    artist_match = False
    album_match = False

    candidate_title = repair_match_key(song.get("title"))
    candidate_album = repair_match_key(song.get("album"))
    candidate_artists = [repair_match_key(artist) for artist in candidate_artist_values(song)]
    candidate_file = candidate_file_stem(song)
    possible_titles = hints.get("possible_titles") or []
    possible_artists = [repair_match_key(artist) for artist in hints.get("possible_artists") or []]
    possible_albums = [repair_match_key(album) for album in hints.get("possible_albums") or []]
    folder_hints = [repair_match_key(hint) for hint in hints.get("folder_hints") or []]

    def add(points: int, reason: str) -> None:
        nonlocal score
        score += points
        reasons.append(f"+{points} {reason}")

    def subtract(points: int, reason: str) -> None:
        nonlocal score
        score -= points
        reasons.append(f"-{points} {reason}")

    for title in possible_titles:
        if is_strong_text_match(title, candidate_title):
            add(90, f"strong title match {title!r}")
            strong_title_match = True
            break

    if not strong_title_match:
        for title in possible_titles:
            if is_strong_text_match(title, candidate_file):
                add(70, f"strong filename title match {title!r}")
                strong_title_match = True
                break

    if possible_artists and candidate_artists:
        for artist in possible_artists:
            if artist in candidate_artists:
                add(35, f"artist match {artist!r}")
                artist_match = True
                break
        else:
            for artist in possible_artists:
                if any(is_strong_text_match(artist, candidate_artist) for candidate_artist in candidate_artists):
                    add(20, f"artist partial match {artist!r}")
                    artist_match = True
                    break

    if not artist_match and candidate_artists:
        for folder_hint in folder_hints:
            if folder_hint in candidate_artists:
                add(20, f"folder/artist hint match {folder_hint!r}")
                artist_match = True
                break

    for album in possible_albums:
        if album and candidate_album == album:
            add(25, f"album match {album!r}")
            album_match = True
            break

    for folder_hint in folder_hints:
        if folder_hint and candidate_album == folder_hint:
            add(15, f"folder/album hint match {folder_hint!r}")
            album_match = True
            break

    hint_year = int(hints.get("year") or 0)
    candidate_year = parse_year(song.get("year"))
    if hint_year and candidate_year and hint_year == candidate_year:
        add(20, f"year match {hint_year}")

    hint_track = int(hints.get("track_number") or 0)
    candidate_track = parse_track_number(song.get("track"))
    if hint_track and candidate_track:
        if hint_track == candidate_track:
            add(40, f"track number match {hint_track}")
        elif album_match:
            strong_track_mismatch = True
            subtract(80, f"track number mismatch expected {hint_track}, got {candidate_track}")
        else:
            # Same song on another release: a different track number is expected.
            reasons.append(f"0 track number {candidate_track} differs from {hint_track} on another album")
    else:
        # Unpadded leading number ("12 Title") may be part of the title: reward a match, never penalize.
        possible_track = int(hints.get("possible_track_number") or 0)
        if possible_track and candidate_track and possible_track == candidate_track:
            add(40, f"possible track number match {possible_track}")

    # Year and track number alone do not identify a song.
    if not (strong_title_match or artist_match or album_match):
        reasons.append("no title, artist or album evidence")
        return 0, reasons, False

    return score, reasons, strong_title_match and not strong_track_mismatch


def score_fallback_repair_candidates(candidates: list[dict], hints: dict) -> list[dict]:
    scored: list[dict] = []
    for candidate in candidates:
        score, reasons, safe_auto = score_repair_candidate(candidate, hints)
        if score <= 0:
            continue

        enriched = dict(candidate)
        enriched["_repair_score"] = score
        enriched["_repair_reasons"] = reasons
        enriched["_repair_safe_auto"] = safe_auto
        scored.append(enriched)

    scored.sort(key=lambda item: int(item.get("_repair_score") or 0), reverse=True)
    log_checks(f"Auto-repair fallback: {len(scored)} scored candidate(s).")
    for index, candidate in enumerate(scored[:15], start=1):
        log_checks(
            f"Auto-repair fallback score {index}: "
            f"score={candidate.get('_repair_score')}, "
            f"safe_auto={candidate.get('_repair_safe_auto')}, "
            f"file={str(candidate.get('file') or '').strip()!r}, "
            f"reasons={candidate.get('_repair_reasons')}"
        )

    return scored


def get_fallback_repair_candidates(old_path: str) -> list[dict]:
    hints = build_repair_hints(old_path)
    log_checks(
        "Auto-repair fallback hints: "
        f"titles={hints.get('possible_titles')}, "
        f"artists={hints.get('possible_artists')}, "
        f"albums={hints.get('possible_albums')}, "
        f"year={hints.get('year')}, "
        f"track={hints.get('track_number')}, "
        f"possible_track={hints.get('possible_track_number')}, "
        f"terms={hints.get('search_terms')}"
    )

    candidates = collect_fallback_repair_candidates(hints)
    return score_fallback_repair_candidates(candidates, hints)


def get_repair_candidates_for_path(old_path: str) -> list[dict]:
    filename, _directory = split_full_path(old_path)
    if not filename:
        log_checks(f"Auto-repair: no filename could be extracted from old path: {old_path!r}")
        return []

    log_checks(f"Auto-repair: primary lookup by exact filename: {filename!r}")
    candidates = query_library_songs_by_filename(filename)
    unique_candidates = get_unique_song_candidates(candidates)
    log_checks(
        f"Auto-repair: primary lookup returned {len(candidates)} raw candidate(s), "
        f"{len(unique_candidates)} unique candidate(s) for {filename!r}."
    )

    if unique_candidates:
        log_checks("Auto-repair: using primary filename candidate strategy.")
        return unique_candidates

    log_checks("Auto-repair: primary lookup returned no candidates; starting fallback heuristics.")
    return get_fallback_repair_candidates(old_path)


def format_repair_candidate_label(song: dict) -> str:
    title = str(song.get("title") or "").strip()
    artist = first_non_empty_text(song.get("artist"))
    album = str(song.get("album") or "").strip()
    file_value = str(song.get("file") or "").strip()
    score = int(song.get("_repair_score") or 0)
    reasons = song.get("_repair_reasons") or []

    parts: list[str] = []
    if score:
        parts.append(str(score))
    if artist:
        parts.append(artist)
    if title:
        parts.append(title)
    if album:
        parts.append(f"[{album}]")

    label = " - ".join(parts) if parts else (file_value or "Unknown candidate")
    if score and reasons:
        label = f"{label} | {', '.join(str(reason) for reason in reasons[:3])}"

    if file_value:
        return f"{label} | {file_value}"

    return label


def log_repair_candidates(old_path: str, candidates: list[dict]) -> None:
    log_checks(f"Auto-repair: missing path: {old_path!r}")
    log_checks(f"Auto-repair: candidate count: {len(candidates)}")
    for index, candidate in enumerate(candidates, start=1):
        log_checks(
            "Auto-repair candidate "
            f"{index}: file={str(candidate.get('file') or '').strip()!r}, "
            f"title={str(candidate.get('title') or '').strip()!r}, "
            f"artist={first_non_empty_text(candidate.get('artist'))!r}, "
            f"album={str(candidate.get('album') or '').strip()!r}"
        )


def choose_repair_candidate(old_path: str, candidates: list[dict]) -> str:
    log_repair_candidates(old_path, candidates)

    if not candidates:
        log_checks("Auto-repair: no repair candidates found.")
        return ""

    scored_candidates = [candidate for candidate in candidates if int(candidate.get("_repair_score") or 0) > 0]
    if scored_candidates:
        sorted_candidates = sorted(scored_candidates, key=lambda item: int(item.get("_repair_score") or 0), reverse=True)
        best = sorted_candidates[0]
        best_score = int(best.get("_repair_score") or 0)
        second_score = int(sorted_candidates[1].get("_repair_score") or 0) if len(sorted_candidates) > 1 else 0
        score_gap = best_score - second_score

        best_safe_auto = bool(best.get("_repair_safe_auto"))
        if best_safe_auto and best_score >= 120 and score_gap >= 35:
            value = str(best.get("file") or "").strip()
            if value:
                log_checks(
                    f"Auto-repair fallback: high-confidence candidate selected automatically: "
                    f"score={best_score}, gap={score_gap}, safe_auto={best_safe_auto}, file={value!r}"
                )
                return value

        log_checks(
            f"Auto-repair fallback: no high-confidence automatic match. "
            f"best_score={best_score}, second_score={second_score}, gap={score_gap}, "
            f"safe_auto={best_safe_auto}."
        )
        candidates = sorted_candidates[:25]
    else:
        matched = find_song_by_file_relaxed(candidates, old_path)
        if matched is not None:
            value = str(matched.get("file") or "").strip()
            if value:
                log_checks(f"Auto-repair: relaxed lookup selected candidate automatically: {value!r}")
                return value

        if len(candidates) == 1:
            value = str(candidates[0].get("file") or "").strip()
            log_checks(f"Auto-repair: single candidate selected automatically: {value!r}")
            return value

    log_checks("Auto-repair: ambiguous candidates found, showing manual selection dialog.")
    labels = ["Skip this track"] + [format_repair_candidate_label(song) for song in candidates]
    selected = xbmcgui.Dialog().select(
        f"Repair missing track: {path_to_label(old_path)}",
        labels,
    )

    if selected < 0:
        log_checks("Auto-repair: manual selection cancelled.")
        raise MusicIPError("Repair cancelled.")

    if selected == 0:
        log_checks("Auto-repair: user skipped this track.")
        return ""

    value = str(candidates[selected - 1].get("file") or "").strip()
    log_checks(f"Auto-repair: user selected repair candidate: {value!r}")
    return value


def choose_repair_candidate_automatic_only(old_path: str, candidates: list[dict]) -> str:
    log_repair_candidates(old_path, candidates)

    if not candidates:
        log_checks("Auto-repair service: no repair candidates found.")
        return ""

    scored_candidates = [candidate for candidate in candidates if int(candidate.get("_repair_score") or 0) > 0]
    if scored_candidates:
        sorted_candidates = sorted(scored_candidates, key=lambda item: int(item.get("_repair_score") or 0), reverse=True)
        best = sorted_candidates[0]
        best_score = int(best.get("_repair_score") or 0)
        second_score = int(sorted_candidates[1].get("_repair_score") or 0) if len(sorted_candidates) > 1 else 0
        score_gap = best_score - second_score
        best_safe_auto = bool(best.get("_repair_safe_auto"))

        high_confidence_candidates = [
            candidate
            for candidate in sorted_candidates
            if bool(candidate.get("_repair_safe_auto"))
            and int(candidate.get("_repair_score") or 0) >= 120
        ]

        if len(high_confidence_candidates) == 1 and best_safe_auto and best_score >= 120 and score_gap >= 35:
            value = str(best.get("file") or "").strip()
            if value:
                log_checks(
                    f"Auto-repair service: high-confidence fallback candidate selected: "
                    f"score={best_score}, gap={score_gap}, file={value!r}"
                )
                return value

        log_checks(
            f"Auto-repair service: no safe automatic fallback match. "
            f"best_score={best_score}, second_score={second_score}, gap={score_gap}, "
            f"safe_auto={best_safe_auto}, high_confidence_count={len(high_confidence_candidates)}."
        )
        return ""

    matched = find_song_by_file_relaxed(candidates, old_path)
    if matched is not None:
        value = str(matched.get("file") or "").strip()
        if value:
            log_checks(f"Auto-repair service: relaxed lookup selected candidate: {value!r}")
            return value

    if len(candidates) == 1:
        value = str(candidates[0].get("file") or "").strip()
        log_checks(f"Auto-repair service: single primary candidate selected: {value!r}")
        return value

    log_checks(f"Auto-repair service: {len(candidates)} unscored candidates found; manual repair required.")
    return ""


def repair_saved_mix_automatic_only(cache_path: str) -> int:
    log_checks(f"Auto-repair service: started for saved mix: {cache_path!r}")

    tracks = load_mix_by_cache_path(cache_path)
    if not tracks:
        log_checks("Auto-repair service: stored mix is empty.")
        return 0

    repaired = 0
    missing = 0
    updated_tracks: list[str] = []
    replaced: list[tuple[str, str]] = []

    for index, track in enumerate(tracks):
        if track_file_exists(track):
            updated_tracks.append(track)
            continue

        missing += 1
        log_checks(f"Auto-repair service: track {index} is missing: {track!r}")

        candidates = get_repair_candidates_for_path(track)
        replacement = choose_repair_candidate_automatic_only(track, candidates)

        if replacement:
            log_checks(f"Auto-repair service: replacing {track!r} with {replacement!r}")
            updated_tracks.append(replacement)
            replaced.append((track, replacement))
            repaired += 1
        else:
            log_checks(f"Auto-repair service: no safe automatic replacement for {track!r}")
            updated_tracks.append(track)

    log_checks(f"Auto-repair service: completed candidate handling. Missing={missing}, repaired={repaired}.")

    if repaired <= 0:
        return 0

    save_mix_by_cache_path(cache_path, updated_tracks)
    record_repair_history(cache_path, replaced, automatic=True)
    analyze_mix_consistency(cache_path)
    log_checks(f"Auto-repair service: saved repaired mix. Repaired={repaired}.")
    return repaired


def record_repair_history(cache_path: str, replaced: list[tuple[str, str]], automatic: bool) -> None:
    old_labels = mix_track_labels(cache_path, [old for old, _new in replaced])
    new_labels = mix_track_labels(cache_path, [new for _old, new in replaced])
    record_mix_history(cache_path, "repaired", automatic=automatic,
                       replaced=[{"old": old, "new": new} for old, new in zip(old_labels, new_labels)])
    record_track_origins(cache_path, [new for _old, new in replaced], "repaired",
                         [f"Replaced the missing file of {old}" for old in old_labels])


def repair_saved_mix_foreground(cache_path: str, progress=None) -> int:
    log_checks(f"Auto-repair: started for saved mix: {cache_path!r}")

    tracks = load_mix_by_cache_path(cache_path)
    if not tracks:
        log_checks("Auto-repair: stored mix is empty.")
        raise MusicIPError("Stored mix is empty.")

    repaired = 0
    missing = 0
    updated_tracks: list[str] = []
    replaced: list[tuple[str, str]] = []

    for index, track in enumerate(tracks):
        if progress:
            progress(int(100 * index / len(tracks)), f"Checking track {index + 1} of {len(tracks)}")
        if track_file_exists(track):
            updated_tracks.append(track)
            continue

        missing += 1
        log_checks(f"Auto-repair: track {index} is missing: {track!r}")
        if progress:
            progress(int(100 * index / len(tracks)), f"Looking for {path_to_label(track)}")

        candidates = get_repair_candidates_for_path(track)
        replacement = choose_repair_candidate(track, candidates)

        if replacement:
            log_checks(f"Auto-repair: replacing {track!r} with {replacement!r}")
            updated_tracks.append(replacement)
            replaced.append((track, replacement))
            repaired += 1
        else:
            log_checks(f"Auto-repair: no replacement selected for {track!r}")
            updated_tracks.append(track)

    log_checks(f"Auto-repair: completed candidate handling. Missing={missing}, repaired={repaired}.")

    if repaired <= 0:
        analyze_mix_consistency(cache_path)
        log_checks("Auto-repair: no tracks were repaired.")
        raise MusicIPError("No tracks were repaired.")

    save_mix_by_cache_path(cache_path, updated_tracks)
    record_repair_history(cache_path, replaced, automatic=False)
    analyze_mix_consistency(cache_path)
    log_checks(f"Auto-repair: saved repaired mix. Repaired={repaired}.")
    return repaired


def query_library_songs_by_filename(filename: str) -> list[dict]:
    if not filename:
        return []

    return audio_library_get_songs_with_metadata_properties(
        {
            "filter": {"field": "filename", "operator": "is", "value": filename},
        },
        f"Filename-only library lookup for {filename!r}",
    )

def query_library_songs_strict(filename: str, directory: str) -> list[dict]:
    if not filename:
        return []

    filters: list[dict] = [
        {"field": "filename", "operator": "is", "value": filename},
    ]

    path_candidates = build_path_candidates(directory)
    log_general(f"Library lookup filename={filename!r} path_candidates={path_candidates!r}", xbmc.LOGDEBUG)
    if path_candidates:
        filters.append({
            "or": [
                {"field": "path", "operator": "is", "value": candidate}
                for candidate in path_candidates
            ]
        })

    return audio_library_get_songs_with_metadata_properties(
        {
            "filter": {"and": filters},
        },
        f"Strict library lookup for {filename!r}",
    )

def first_non_empty_text(value: object) -> str:
    if isinstance(value, list):
        parts = [str(item).strip() for item in value if str(item).strip()]
        return ' / '.join(parts)
    return str(value or '').strip()


def parse_duration_seconds(value: object) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def parse_year(value: object) -> int:
    try:
        year = int(value or 0)
    except (TypeError, ValueError):
        return 0

    if year <= 0:
        return 0

    return year


def parse_track_number(value: object) -> int:
    if isinstance(value, list):
        value = value[0] if value else 0

    text = str(value or "").strip()
    if not text:
        return 0

    try:
        return max(0, int(text))
    except (TypeError, ValueError):
        match = re.match(r"^\s*(\d{1,3})", text)
        if not match:
            return 0
        try:
            return max(0, int(match.group(1)))
        except (TypeError, ValueError):
            return 0


def normalize_genres(value: object) -> list[str]:
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]

    text_value = str(value or '').strip()
    if not text_value:
        return []

    return [text_value]


def format_genres(value: object) -> str:
    return ' / '.join(normalize_genres(value))


def format_decade(year: int) -> str:
    parsed_year = parse_year(year)
    if parsed_year <= 0:
        return ''

    decade_start = (parsed_year // 10) * 10
    return f"{decade_start}s"


def format_duration(duration: int) -> str:
    seconds = parse_duration_seconds(duration)
    if seconds <= 0:
        return ""

    hours, remainder = divmod(seconds, 3600)
    minutes, seconds = divmod(remainder, 60)

    if hours > 0:
        return f"{hours:d}:{minutes:02d}:{seconds:02d}"

    return f"{minutes:d}:{seconds:02d}"


def extract_song_metadata(song: dict) -> dict[str, str]:
    artist_value = ''
    for key in ('artist', 'displayartist', 'albumartist'):
        artist_value = first_non_empty_text(song.get(key))
        if artist_value:
            break

    year_value = parse_year(song.get('year'))

    return {
        'songid': int(song.get('songid') or 0),
        'title': str(song.get('title') or '').strip(),
        'artist': artist_value,
        'album': str(song.get('album') or '').strip(),
        'genre': normalize_genres(song.get('genre')),
        'year': year_value,
        'decade': format_decade(year_value),
        'duration': parse_duration_seconds(song.get('duration')),
        'thumbnail': str(song.get('thumbnail') or '').strip(),
        'fanart': str(song.get('fanart') or '').strip(),
    }


def get_library_track_metadata(path: str) -> dict[str, str]:
    filename, directory = split_full_path(path)
    if not filename:
        return {}

    strict_candidates = query_library_songs_strict(filename, directory)
    log_general(f"Strict library lookup returned {len(strict_candidates)} candidate song(s) for {path}", xbmc.LOGDEBUG)

    matched_song = find_song_by_file_relaxed(strict_candidates, path)
    if matched_song is not None:
        return extract_song_metadata(matched_song)

    if len(strict_candidates) == 1:
        log_general("Using single strict library candidate without file-match confirmation.", xbmc.LOGDEBUG)
        return extract_song_metadata(strict_candidates[0])

    filename_candidates = query_library_songs_by_filename(filename)
    log_general(f"Filename-only library lookup returned {len(filename_candidates)} candidate song(s) for {path}", xbmc.LOGDEBUG)

    matched_song = find_song_by_file_relaxed(filename_candidates, path)
    if matched_song is not None:
        return extract_song_metadata(matched_song)

    if len(filename_candidates) == 1:
        log_general("Using single filename-only library candidate without file-match confirmation.", xbmc.LOGDEBUG)
        return extract_song_metadata(filename_candidates[0])

    if strict_candidates:
        log_general("No unique relaxed match found in strict library candidates.", xbmc.LOGDEBUG)
        log_library_candidates(path, strict_candidates)
    if filename_candidates:
        log_general("No unique relaxed match found in filename-only library candidates.", xbmc.LOGDEBUG)
        log_library_candidates(path, filename_candidates)

    return {}

def get_track_metadata(
    path: str,
    sidecar_snapshot: dict | None = None,
    allow_live_lookup: bool = True,
    include_player_metadata: bool = True,
) -> dict[str, object]:
    metadata = build_empty_track_metadata(path)

    cached_snapshot = normalize_track_metadata_snapshot(path, sidecar_snapshot)
    if track_metadata_snapshot_has_payload(path, cached_snapshot):
        metadata.update(cached_snapshot)
    else:
        cache_data = read_track_metadata_cache(path)
        if cache_data:
            metadata.update(cache_data)
        elif allow_live_lookup:
            library_data = get_library_track_metadata(path)
            if library_data:
                snapshot = normalize_track_metadata_snapshot(
                    path,
                    library_data,
                    cached_ts=int(time.time()),
                    library_freshest_ts=get_cached_audio_library_freshest_ts(allow_query=True),
                )
                write_track_metadata_cache(path, snapshot)
                metadata.update(snapshot)

    # A Discovery snippet's player tag carries "Artist - Title" as its title, so callers building
    # labels while a snippet plays can leave the player out.
    current_data = get_current_player_metadata(path) if include_player_metadata else {}
    for key, value in current_data.items():
        if value:
            metadata[key] = value

    metadata['genre'] = normalize_genres(metadata.get('genre'))
    metadata['year'] = parse_year(metadata.get('year'))
    metadata['decade'] = format_decade(metadata.get('year'))
    metadata['duration'] = parse_duration_seconds(metadata.get('duration'))
    return metadata

def get_kodi_setting_value_safe(setting_id: str):
    try:
        return execute_jsonrpc("Settings.GetSettingValue", {"setting": setting_id}).get("value")
    except Exception as exc:
        log_general(f"Could not read Kodi setting {setting_id!r}: {exc}", xbmc.LOGDEBUG)
        return None


def get_kodi_music_track_template() -> str:
    global KODI_MUSIC_TRACK_TEMPLATE_CACHE

    cached_value = globals().get("KODI_MUSIC_TRACK_TEMPLATE_CACHE")
    if isinstance(cached_value, str) and cached_value:
        return cached_value

    for setting_id in KODI_MUSIC_TRACK_TEMPLATE_SETTING_CANDIDATES:
        value = get_kodi_setting_value_safe(setting_id)
        if isinstance(value, str) and "%" in value:
            KODI_MUSIC_TRACK_TEMPLATE_CACHE = value
            log_general(f"Using Kodi music track template from {setting_id!r}: {value!r}", xbmc.LOGDEBUG)
            return value

    KODI_MUSIC_TRACK_TEMPLATE_CACHE = KODI_MUSIC_TRACK_TEMPLATE_FALLBACK
    log_general(
        f"Using fallback Kodi music track template: {KODI_MUSIC_TRACK_TEMPLATE_FALLBACK!r}",
        xbmc.LOGINFO,
    )
    return KODI_MUSIC_TRACK_TEMPLATE_CACHE

def format_template_optional_blocks(template: str, values: dict[str, str]) -> str:
    def replace_optional(match):
        content = match.group(1)

        tokens = re.findall(r"%[A-Za-z]", content)
        for token in tokens:
            if not str(values.get(token, "")).strip():
                return ""

        result = content
        for token, value in values.items():
            result = result.replace(token, str(value or ""))

        return result

    return re.sub(r"\[([^\[\]]*)\]", replace_optional, template)


def cleanup_music_label(label: str, fallback: str) -> str:
    value = re.sub(r"\s+", " ", str(label or "")).strip()
    value = re.sub(r"^\s*[-–—:|]+\s*", "", value)
    value = re.sub(r"\s*[-–—:|]+\s*$", "", value)
    value = value.strip()
    return value or fallback


UNKNOWN_ARTIST_LABEL = "(Unknown Artist)"
UNKNOWN_TITLE_LABEL = "(Unknown Title)"


def format_mix_track_label(path: str, metadata: dict, mix_position: int) -> str:
    # Placeholders keep the template's separators meaningful ("1. (Unknown Artist) - Title", not "1. - Title").
    title = str(metadata.get("title") or path_to_label(path) or "").strip() or UNKNOWN_TITLE_LABEL
    artist = str(metadata.get("artist") or "").strip() or UNKNOWN_ARTIST_LABEL
    album = str(metadata.get("album") or "").strip()

    try:
        number = str(int(mix_position)) if int(mix_position) > 0 else ""
    except Exception:
        number = ""

    fallback = title or path_to_label(path)
    template = get_kodi_music_track_template()

    values = {
        "%N": number,
        "%A": artist,
        "%T": title,
        "%B": album,
        "%L": album,
    }

    label = format_template_optional_blocks(template, values)
    for token, value in values.items():
        label = label.replace(token, str(value or ""))

    # Remove unknown template tokens only if they are isolated leftovers.
    label = re.sub(r"%[A-Za-z]", "", label)
    return cleanup_music_label(label, fallback)


def apply_music_metadata(
    list_item: xbmcgui.ListItem,
    title: str,
    artist: str = '',
    album: str = '',
    year: int = 0,
    duration: int = 0,
    genres: object = None,
    track_number: int = 0,
) -> None:
    try:
        music_tag = list_item.getMusicInfoTag()
        if artist or album or track_number or duration:
            music_tag.setTitle(title)
        # else: a menu entry (an action, a folder of the add-on, a saved mix), shown by its label. Without a title
        # (and without an artist, see F28) Kodi doesn't take an action entry for a music file and adds no
        # "Information" of its own (song information) to its context menu.
        if artist:
            music_tag.setArtist(artist)
        if album:
            music_tag.setAlbum(album)

        try:
            parsed_track = int(track_number or 0)
            if parsed_track > 0:
                music_tag.setTrack(parsed_track)
        except Exception:
            pass

        genre_values = normalize_genres(genres)
        if genre_values:
            try:
                music_tag.setGenres(genre_values)
            except Exception:
                pass

        parsed_year = parse_year(year)
        if parsed_year > 0:
            try:
                music_tag.setYear(parsed_year)
            except Exception:
                pass

        duration_seconds = parse_duration_seconds(duration)
        if duration_seconds > 0:
            music_tag.setDuration(duration_seconds)
    except Exception:
        pass


def apply_music_extra_properties(
    list_item: xbmcgui.ListItem,
    decade: str = '',
    genres: object = None,
) -> None:
    decade_label = str(decade or '').strip()
    genre_label = format_genres(genres)

    try:
        if decade_label:
            list_item.setProperty('MusicIP.Decade', decade_label)
        if genre_label:
            list_item.setProperty('MusicIP.Genre', genre_label)
    except Exception:
        pass


def apply_music_path(list_item: xbmcgui.ListItem, path: str) -> None:
    list_item.setPath(path)
    try:
        music_tag = list_item.getMusicInfoTag()
        music_tag.setURL(path)
    except Exception:
        pass
    mark_as_song(list_item)


def mark_as_song(list_item: xbmcgui.ListItem) -> None:
    """A song to Kodi (ListItem.DBTYPE "song"), as a library song is: Kodi's context menu then offers "Create Incipit
    mix" and "Start Incipit radio" on it too, in the add-on's lists and in Now playing (roadmap I56)."""
    try:
        list_item.getMusicInfoTag().setMediaType("song")
    except Exception:
        pass


def apply_music_artwork(
    list_item: xbmcgui.ListItem,
    thumbnail: str = '',
    fanart: str = '',
) -> None:
    art: dict[str, str] = {}

    if thumbnail:
        art['thumb'] = thumbnail
        art['icon'] = thumbnail

    if fanart:
        art['fanart'] = fanart

    if not art:
        return

    try:
        list_item.setArt(art)
    except Exception:
        pass


def format_track_details(
    year: int = 0,
    decade: str = '',
    genres: object = None,
    duration: int = 0,
) -> str:
    parts: list[str] = []

    decade_label = (decade or format_decade(year)).strip()
    if decade_label:
        parts.append(decade_label)

    genre_label = format_genres(genres)
    if genre_label:
        parts.append(genre_label)

    duration_label = format_duration(duration)
    if duration_label:
        parts.append(duration_label)

    return " | ".join(parts)


def apply_track_detail_display(
    list_item: xbmcgui.ListItem,
    year: int = 0,
    decade: str = '',
    genres: object = None,
    duration: int = 0,
) -> None:
    label = format_track_details(year=year, decade=decade, genres=genres, duration=duration)
    if not label:
        return

    try:
        list_item.setLabel2(label)
    except Exception:
        pass


def add_error_item(label: str) -> None:
    item = xbmcgui.ListItem(label=label, offscreen=True)
    try:
        apply_music_metadata(item, label)
    except Exception:
        pass
    add_directory_item(HANDLE, "", item, isFolder=False)


# --- The Info key ("i", a remote's info button) in the music windows: for an entry of this add-on with an
# information of its own (MusicIP.InfoAction: a mix, a favourite station, the playing station) that one, for
# everything else Kodi's (songs, albums, also the tracks of a mix), as if the key had gone to Kodi.

def run_selected_info_action() -> None:
    try:
        url = (xbmc.getInfoLabel("ListItem.Property(MusicIP.InfoAction)") or "").strip()
    except Exception:
        url = ""
    if not url.startswith(f"plugin://{ADDON_ID}/"):
        xbmc.executebuiltin("Action(Info)")
        return
    router(dict(parse_qsl(url.split("?", 1)[1] if "?" in url else "")))


# --- The mix keys (Del, "m", "l"; the keymap in MUSICIP_KEYMAP_CONTENT) are for quick editing of a mix: on a song of a
# mix's listing they do "Remove from mix", "More like this", "Less like this"; Del also on a song of the playing mix in
# Kodi's Now playing playlist (removed from the mix, and Kodi removes the entry). Everywhere else a key does what
# Kodi's own keymap has it do in that window (findings F67): Del removes a playlist entry, "m" opens Kodi's menu.
# A key in a user keymap replaces Kodi's binding for its window, so the handler has to pass it on.

MIX_KEYS = {  # the item's property with the add-on's action -> (its name, Kodi's action for the key: window -> action)
    "MusicIP.MixAction.Remove": ("Remove from mix", {"musicplaylist": "Delete"}),  # Kodi binds Del nowhere else here
    "MusicIP.MixAction.MoreLikeThis": ("More like this", {"musicplaylist": "Menu", "music": "Menu"}),  # global "m"
    "MusicIP.MixAction.LessLikeThis": ("Less like this", {}),  # "l": nothing in Kodi's music windows
}


def active_music_window() -> str:
    """ "musicplaylist" (Now playing), "music" (the library and the add-on's lists) or ""."""
    for window in ("musicplaylist", "music"):
        try:
            if xbmc.getCondVisibility(f"Window.IsActive({window})"):
                return window
        except Exception:
            continue
    return ""


def run_selected_mix_keyboard_action(property_name: str, action_label: str = "") -> None:
    name, kodi_actions = MIX_KEYS.get(property_name, (action_label, {}))
    try:
        command = (xbmc.getInfoLabel(f"ListItem.Property({property_name})") or "").strip()
    except Exception:
        command = ""
    window = active_music_window()

    if command:
        try:
            xbmc.executebuiltin(command)
            log_mixing(f"Keyboard shortcut executed {name}: {command}", xbmc.LOGINFO)
        except Exception as exc:
            log_mixing(f"Keyboard shortcut failed for {name}: {exc}", xbmc.LOGERROR)
            notify(str(exc), xbmcgui.NOTIFICATION_ERROR)
    elif property_name == "MusicIP.MixAction.Remove" and window == "musicplaylist" and remove_playlist_song_from_mix():
        pass
    else:
        kodi_action = kodi_actions.get(window, "")
        if kodi_action:
            xbmc.executebuiltin(f"Action({kodi_action})")
        log_mixing(f"Keyboard shortcut {name}: the selected item is no song of a mix ({window or 'other'} window); "
                   + (f"passed on to Kodi ({kodi_action})." if kodi_action else "Kodi binds nothing to the key here."))

    finish_plugin_action()


def remove_playlist_song_from_mix() -> bool:
    """Del in Kodi's Now playing playlist on a song of the playing mix: it leaves the mix, and Kodi removes the entry
    (it keeps the one that plays: that song plays to its end). False when the song isn't one of the playing mix."""
    try:
        selected = (xbmc.getInfoLabel("ListItem.FileNameAndPath") or "").strip()
    except Exception:
        selected = ""
    cache_path = playing_mix_cache_path() if selected else ""
    if not cache_path:
        return False
    song = playlist_track_identity(selected)
    track = next((track for track in load_mix_by_cache_path(cache_path) if canonical_audio_path(track) == song), "")
    if not track:
        log_mixing(f"Keyboard shortcut Remove from mix: {selected!r} in the playlist is not in the playing mix "
                   f"{os.path.basename(cache_path)!r}.")
        return False
    name = mix_name(get_saved_mix_metadata(cache_path)) or os.path.basename(cache_path)
    try:
        remove_track_from_mix("", 0, -1, track, cache_path=cache_path)
    except MusicIPError as exc:
        notify(str(exc), xbmcgui.NOTIFICATION_ERROR)
        log_mixing(f"Keyboard shortcut Remove from mix in the playlist failed: {exc}", xbmc.LOGERROR)
        return True
    playing = canonical_audio_path(str(get_current_music_tag_url() or "")) == song
    xbmc.executebuiltin("Action(Delete)")  # Kodi's own Del: the entry leaves the playlist
    label = mix_track_labels(cache_path, [track])[0]
    log_mixing(f"Keyboard shortcut Remove from mix in the Now playing playlist: {label!r} removed from {name!r} "
               f"({os.path.basename(cache_path)}); " + ("it plays now, so Kodi keeps its entry until it ends."
                                                         if playing else "Kodi removes its entry."), xbmc.LOGINFO)
    notify(plain(f"Removed from {name}: {label}"))
    return True


def get_current_music_tag_url() -> str:
    tag = get_current_music_tag()
    try:
        return (tag.getURL() or "").strip() if tag is not None else ""
    except Exception:
        return ""


# --- Where a mix's tracks came from: kept with the mix ("track_origins": path -> origin, note), shown in the
# track list (the second text) and in the track's information (its comment). Tracks without one came with the mix.

TRACK_ORIGIN_LABELS = {"seed": "Seed", "more_like_this": "More like this", "repaired": "Repaired",
                       "ai": "Checks"}


def record_track_origins(cache_path: str, tracks: list[str], origin: str, notes: list[str] | None = None) -> None:
    meta_path = mix_meta_path_from_cache_path(cache_path)
    meta = load_json_file(meta_path)
    origins = meta.get("track_origins") if isinstance(meta.get("track_origins"), dict) else {}
    for index, track in enumerate(tracks):
        note = notes[index] if notes and index < len(notes) else ""
        origins[canonical_audio_path(track)] = {"origin": origin, "note": note, "ts": int(time.time())}
    meta["track_origins"] = origins
    save_json_file(meta_path, meta)


def track_origin(meta: dict, path: str, seed: str = "") -> dict:
    """{"origin", "note"} for a track of the mix; {} for one that came with the mix."""
    if seed and canonical_audio_path(path) == canonical_audio_path(seed):
        return {"origin": "seed", "note": "The song the mix was made from"}
    origins = meta.get("track_origins") if isinstance(meta.get("track_origins"), dict) else {}
    origin = origins.get(canonical_audio_path(path))
    if isinstance(origin, dict) and origin.get("origin") in TRACK_ORIGIN_LABELS:
        return origin
    # Mixes tidied up before origins were kept: the last tidy-up's replacements
    for change in get_mix_assist_section(meta).get("replaced") or []:
        if canonical_audio_path(str(change.get("new") or "")) == canonical_audio_path(path):
            return {"origin": "ai", "note": ai_replacement_note(change)}
    return {}


def ai_replacement_note(change: dict) -> str:
    return f"Replaced by the checks: {change.get('old_label', '')} ({change.get('reason', '')})"


def add_track_item(
    seed: str,
    size: int,
    index: int,
    path: str,
    cache_path: str = '',
    metadata: dict | None = None,
    unsaved: bool = False,
    origin: dict | None = None,
) -> None:
    metadata = metadata if isinstance(metadata, dict) else get_track_metadata(path)
    mix_position = int(index) + 1
    title = metadata.get('title') or path_to_label(path)
    label = format_mix_track_label(path, metadata, mix_position)
    missing = is_track_missing(path)
    display_label = problem_marker_label(label) if missing else label
    list_item = xbmcgui.ListItem(label=display_label, offscreen=True)
    list_item.setProperty("IsPlayable", "true")
    list_item.setProperty("MusicIP.OriginalTitle", str(title or ""))
    list_item.setProperty("MusicIP.DisplayTitle", str(display_label or ""))
    if missing:
        list_item.setProperty("MusicIP.Missing", "true")
    apply_music_metadata(
        list_item,
        display_label,
        artist=metadata.get('artist', ''),
        album=metadata.get('album', ''),
        year=parse_year(metadata.get('year')),
        duration=parse_duration_seconds(metadata.get('duration')),
        genres=metadata.get('genre'),
        track_number=mix_position,
    )
    apply_music_extra_properties(
        list_item,
        decade=str(metadata.get('decade') or ''),
        genres=metadata.get('genre'),
    )
    apply_track_detail_display(
        list_item,
        year=parse_year(metadata.get('year')),
        decade=str(metadata.get('decade') or ''),
        genres=metadata.get('genre'),
        duration=parse_duration_seconds(metadata.get('duration')),
    )
    if origin:
        details = format_track_details(year=parse_year(metadata.get('year')), decade=str(metadata.get('decade') or ''),
                                       genres=metadata.get('genre'), duration=parse_duration_seconds(metadata.get('duration')))
        list_item.setLabel2(plain(" · ".join(part for part in (TRACK_ORIGIN_LABELS[origin["origin"]], details) if part)))
        list_item.setLabel(origin_suffix(display_label, TRACK_ORIGIN_LABELS[origin["origin"]]))
        list_item.setProperty("MusicIP.Origin", origin["origin"])
        if origin.get("note"):
            try:
                list_item.getMusicInfoTag().setComment(plain(origin["note"]))
            except Exception:
                pass
    if missing:
        try:
            list_item.setLabel2("[B][COLOR red]![/COLOR][/B] Missing file")
        except Exception:
            pass
    apply_music_path(list_item, path)
    apply_music_artwork(
        list_item,
        thumbnail=metadata.get('thumbnail', ''),
        fanart=metadata.get('fanart', ''),
    )

    refresh_action = build_refresh_action(seed, size, cache_path=cache_path)
    more_like_this_action = build_more_like_this_action(seed, size, index, path, cache_path=cache_path)
    remove_action = build_remove_action(seed, size, index, path, cache_path=cache_path)

    list_item.setProperty("MusicIP.MixAction.Remove", remove_action)
    list_item.setProperty("MusicIP.MixAction.MoreLikeThis", more_like_this_action)

    context_items = [
        ("Refresh mix", refresh_action),
        ("More like this", more_like_this_action),
    ]

    if index > 0:
        less_like_this_action = build_less_like_this_action(seed, size, index, path, cache_path=cache_path)
        list_item.setProperty("MusicIP.MixAction.LessLikeThis", less_like_this_action)
        context_items.append(("Less like this", less_like_this_action))
    else:
        list_item.setProperty("MusicIP.MixAction.LessLikeThis", "")

    context_items.append(("Remove from mix", remove_action))
    if unsaved and cache_path:
        context_items.append(("Save mix", build_save_mix_action(cache_path)))
    list_item.addContextMenuItems(context_items)

    url = addon_url(
        action="play_track",
        path=path,
    )
    add_directory_item(HANDLE, url, list_item, isFolder=False)

def add_saved_mix_date_item(date_key: str, cache_paths: list[str]) -> None:
    count = len(cache_paths)
    inconsistent = 0

    for cache_path in cache_paths:
        try:
            tracks = load_mix_by_cache_path(cache_path)
            meta = get_saved_mix_metadata(cache_path, tracks)
            if is_mix_inconsistent(meta):
                inconsistent += 1
        except Exception:
            pass

    label = f"{date_key} ({count} mix{'es' if count != 1 else ''})"
    warning_label = ""
    if inconsistent:
        warning_label = f"{inconsistent} warning{'s' if inconsistent != 1 else ''}"
        label = problem_marker_label(f"{label} | {warning_label}")

    list_item = xbmcgui.ListItem(label=label, offscreen=True)
    if warning_label:
        try:
            list_item.setLabel2(warning_label)
        except Exception:
            pass
    apply_music_metadata(list_item, label)
    list_item.setProperty("IsPlayable", "false")
    list_item.addContextMenuItems([
        ("Delete mixes from this date", build_cleanup_date_action(date_key, include_older=False)),
        ("Delete mixes from this date and older", build_cleanup_date_action(date_key, include_older=True)),
    ])
    add_directory_item(
        HANDLE,
        build_saved_date_browse_url(date_key),
        list_item,
        isFolder=True,
    )


def add_saved_mix_item(cache_path: str, playing: str | None = None) -> None:
    """A saved mix in its date's folder; playing: the playing mix's file (looked up when not given)."""
    playing = playing_mix_cache_path() if playing is None else playing
    tracks = load_mix_by_cache_path(cache_path)
    meta = get_saved_mix_metadata(cache_path, tracks)
    label = format_saved_mix_label(meta)
    consistency_label = get_consistency_label(meta)
    inconsistent = is_mix_inconsistent(meta)

    display_label = problem_marker_label(label) if inconsistent else label
    list_item = xbmcgui.ListItem(label=display_label, offscreen=True)
    apply_music_metadata(list_item, display_label)
    apply_saved_mix_info_metadata(list_item, cache_path)
    album = apply_mix_album_metadata(list_item, cache_path, tracks, meta)
    apply_mix_assist_album_metadata(list_item, meta, album)
    list_item.setProperty("IsPlayable", "false")
    if inconsistent:
        list_item.setProperty("MusicIP.Inconsistent", "true")

    maintenance = []
    repair_readiness = {}
    if inconsistent:
        repair_readiness = get_or_update_mix_repair_readiness(cache_path, tracks, meta)
        if is_repair_ready(repair_readiness):
            maintenance.append(("Auto-repair this mix", build_repair_mix_action(cache_path)))
        else:
            maintenance.append((
                repair_readiness_action_label(repair_readiness),
                build_update_library_before_repair_action(cache_path),
            ))
    now_playing = bool(playing) and canonical_audio_path(playing) == canonical_audio_path(cache_path)
    if now_playing:  # the playing icon, as in the other lists; its collage stays the thumbnail
        list_item.setArt({"icon": media_icon(PLAYING_ICON)})
    list_item.addContextMenuItems(mix_context_menu(
        cache_path, playing=now_playing, recent=recent_mix_entry(cache_path), maintenance=maintenance,
        remove=("Remove from saved mixes", build_cleanup_saved_mix_action(cache_path))))

    updated_ts = int(meta.get("updated_ts") or 0)
    detail_parts: list[str] = [album["seed_label"]] if album["seed_label"] else []
    if updated_ts > 0:
        detail_parts.append(time.strftime("%H:%M", time.localtime(updated_ts)))  # the date is the folder's
    if consistency_label and consistency_label != "OK":
        detail_parts.append(consistency_label)
    if inconsistent and repair_readiness and not is_repair_ready(repair_readiness):
        detail_parts.append(repair_readiness_action_label(repair_readiness))
    if detail_parts:
        set_second_line(list_item, plain(" · ".join(detail_parts)))

    add_directory_item(
        HANDLE,
        build_saved_browse_url(cache_path),
        list_item,
        isFolder=True,
    )


# --- Menu icons: the add-on's own (resources/media, drawn by tools/make_icons.py from Font Awesome, like Arctic
# Fuse's), or the skin's default icons by name. Radio and Discovery show what they are doing.

SKIN_FOLDER_ICON = "DefaultFolder.png"
CURRENT_MIX_ICON = "DefaultMusicPlaylists.png"


def media_icon(name: str) -> str:
    return os.path.join(ADDON.getAddonInfo("path"), "resources", "media", f"icon-{name}.png")


def set_item_icon(item: xbmcgui.ListItem, icon: str) -> None:
    item.setArt({"icon": icon, "thumb": icon})


def discovery_icon() -> str:
    """Searching while Discovery mode plays its snippets (not the radio's scan), else the compass."""
    state = get_discovery_state()
    return media_icon("searching" if state.get("enabled") and state.get("owner") != "radio" else "discovery")


def radio_icon() -> str:
    """Searching while the radio scans, else the radio (a playing station has the "Current station" entry, with the
    playing icon)."""
    return media_icon("searching" if radio_phase() == "seeking" else "radio")


# --- Second lines ---------------------------------------------------------------------------------------------
# Kodi rewrites an add-on entry's Label2 from the listing's label masks: by default folders get none and files
# their duration, so setLabel2() alone never shows (skins then show e.g. "Folder"). A listing that wants its
# second lines puts them in the entries' album field as well, and asks Kodi for "%B" as the second label
# (keep_second_lines). Not the artist field: an entry with an artist is a song to Kodi (ListItem.DBType "song"),
# and Kodi adds its own "Information" and the song context items to it; an entry with the media type "music"
# gets Kodi's "Information" too. Only entries without artist and media type get none (findings F28).

def keep_second_lines() -> None:
    xbmcplugin.addSortMethod(HANDLE, xbmcplugin.SORT_METHOD_UNSORTED, labelMask="%L", label2Mask="%B")


def set_second_line(item: xbmcgui.ListItem, text: str) -> None:
    item.setLabel2(text)
    try:
        item.getMusicInfoTag().setAlbum(text)
    except Exception:
        pass


def origin_suffix(label: str, origin_label: str) -> str:
    """A track's origin after its label, quieter than the label (a file entry's second line is its duration)."""
    return f"{label}  [COLOR FF8C929C]{origin_label}[/COLOR]"


# --- What runs, as the first screen's second texts -------------------------------------------------------------

def format_mix_length(seconds: int) -> str:
    minutes = max(0, int(seconds)) // 60
    return f"{minutes // 60} h {minutes % 60:02d} min" if minutes >= 60 else f"{minutes} min"


def current_mix_status(meta: dict, tracks: list[str]) -> str:
    """"Name · 2 h 41 min · not saved" (the length from the tracks' metadata, "40 tracks" without it)."""
    durations = [int(snapshot.get("duration") or 0) for snapshot in mix_track_snapshot_list(meta, tracks)]
    length = format_mix_length(sum(durations)) if any(durations) else f"{len(tracks)} tracks"
    parts = [saved_mix_name(meta), length, "saved" if is_mix_saved(meta) else "not saved"]
    return " · ".join(part for part in parts if part)


def radio_status() -> str:
    """The Radio entry's second text: the snippet while it scans (a playing station has the "Current station"
    entry, which shows what it plays)."""
    if radio_phase() != "seeking":
        return ""
    discovery = get_discovery_state()
    snippet = str(discovery.get("current_label") or "").strip()
    return f"Scanning: {snippet}{album_suffix(discovery.get('current_song'))}" if snippet else "Scanning"


def current_station_status(state: dict) -> str:
    """"Night Drive: Air - La femme d'argent · Moon Safari (1998)": what the playing station plays."""
    return radio_station_label(state) + album_suffix(state.get("current_song"))


def album_suffix(path: object) -> str:
    """" · Moon Safari (1998)": the album and year of a song, from the library (or what is known of it)."""
    path = str(path or "").strip()
    if not path:
        return ""
    try:
        metadata = get_track_metadata(path, allow_live_lookup=True, include_player_metadata=False)
    except Exception:
        return ""
    album = str(metadata.get("album") or "").strip()
    year = parse_year(metadata.get("year"))
    text = f"{album} ({year})" if album and year else album or (str(year) if year else "")
    return f" · {text}" if text else ""


def radio_station_label(state: dict) -> str:
    """What the station plays, after its name (a favourite's, or the AI's) when it has one."""
    song = str(state.get("current_label") or "").strip()
    name = station_name(state)
    return f"{name}: {song}" if name and song else name or song


def discovery_status() -> str:
    """The Mix mode entry's second text: the snippet playing (not the radio's scan, which the Radio entry shows)."""
    state = get_discovery_state()
    if not state.get("enabled") or state.get("owner") == "radio":
        return ""
    label = str(state.get("current_label") or "").strip()
    return label + album_suffix(state.get("current_song")) if label else "Playing snippets"


PLAYING_ICON = "playing-red"  # the first screen's entry for what plays: Current mix, Playing mix, Current station


# --- Context menus of stations and mixes: one shape for each kind, wherever an entry is listed -------------------
# (The listener's wish, 2026-12-07: "as much consistency as possible for all radio station and mix type items".)
# Every station (Current station, Favourite stations, Recent stations) and every mix (Current mix, Playing mix,
# Saved mixes, Recent mixes) offers the same entries in the same order, each where it applies:
#   Resume · Play · Open the mix · Information · Save mix / Save as favourite
#   station · Checks... / Station settings... · Rename · Check consistency (and a mix's repair) · Scan again ·
#   Stop radio · Remove from <the list>
# What plays is neither resumed nor started again; only what plays has Scan again and Stop radio; "Remove from
# <the list>" is the list's own and asks first. The Info key opens the same information as "Information".

def station_context_menu(playing: bool = False, favourite: dict | None = None, recent: dict | None = None,
                         info: dict | None = None, remove: tuple[str, str] | None = None) -> list[tuple[str, str]]:
    """A station's context menu. favourite: the favourite it is (as saved now); recent: its entry among the recent
    stations; info: the query of its information; remove: (label, action) of its list's removal."""
    favourite_id = str((favourite or {}).get("id") or "")
    recent_id = str((recent or {}).get("id") or "")
    menu = []
    if not playing and recent_id:
        menu.append(("Resume", run_plugin_url(action="radio_resume_recent", id=recent_id,
                                                                nonce=new_nonce())))
    if not playing and (favourite_id or recent_id):
        menu.append(("Play",
                     run_plugin_url(action="radio_play_favourite", id=favourite_id, nonce=new_nonce()) if favourite_id
                     else run_plugin_url(action="radio_restart_recent", id=recent_id, nonce=new_nonce())))
    if info:
        menu.append(("Information", run_plugin_url(**info, nonce=new_nonce())))
    if not favourite_id and (playing or recent_id):
        menu.append(("Save as favourite station",
                     run_plugin_url(action="radio_save_favourite", nonce=new_nonce()) if playing
                     else run_plugin_url(action="radio_save_recent", id=recent_id, nonce=new_nonce())))
    if favourite_id:
        menu.append(("Station settings...",
                     run_plugin_url(action="radio_favourite_settings", id=favourite_id, nonce=new_nonce())))
        menu.append(("Rename", run_plugin_url(action="radio_rename_favourite", id=favourite_id, nonce=new_nonce())))
    if playing:
        menu.append(("Scan again", run_plugin_url(action="radio_retune", nonce=new_nonce())))
        menu.append(("Stop radio", run_plugin_url(action="radio_stop", nonce=new_nonce())))
    if remove and not playing:
        menu.append(remove)
    return menu


def mix_context_menu(cache_path: str, playing: bool = False, recent: dict | None = None, open_mix: bool = False,
                     maintenance: list[tuple[str, str]] | None = None,
                     remove: tuple[str, str] | None = None) -> list[tuple[str, str]]:
    """A mix's context menu. recent: its entry among the recent mixes; open_mix: where a click doesn't open it
    already; maintenance: a saved mix's repair entries, after "Check consistency"; remove: (label, action) of its
    list's removal. A mix whose files are gone (an unsaved mix a new one replaced) can only be resumed or played
    from the start: both restore it first."""
    exists = bool(cache_path) and bool(xbmcvfs.exists(cache_path))
    saved = exists and is_mix_saved(load_json_file(mix_meta_path_from_cache_path(cache_path)))
    recent_id = str((recent or {}).get("id") or "")
    menu = []
    if not playing and recent_id:
        menu.append(("Resume", run_plugin_url(action="mix_resume_recent", id=recent_id,
                                                                nonce=new_nonce())))
    if not playing and (exists or recent_id):
        menu.append(("Play",
                     run_plugin_url(action="mix_play", cache_path=cache_path, nonce=new_nonce()) if exists
                     else run_plugin_url(action="mix_resume_recent", id=recent_id, start="1", nonce=new_nonce())))
    if open_mix and exists:
        menu.append(("Open the mix", f"Container.Update({build_saved_browse_url(cache_path)})"))
    if exists:
        menu.append(("Information", run_plugin_url(action="mix_info", cache_path=cache_path, nonce=new_nonce())))
        if not saved:
            menu.append(("Save mix", build_save_mix_action(cache_path)))
        menu.append(("Checks...", build_mix_assist_action("mix_assist_menu", cache_path)))
        if saved:
            menu.append(("Rename", run_plugin_url(action="mix_rename", cache_path=cache_path, nonce=new_nonce())))
        menu.append(("Check consistency", build_check_mix_action(cache_path)))
        menu += list(maintenance or [])
    if remove and not playing:
        menu.append(remove)
    return menu


def recent_mix_entry(cache_path: str) -> dict | None:
    """The mix's entry among the recent mixes, if it has one."""
    return recent_store.find(recent_mixes_folder(), recent_mix_id(cache_path)) if cache_path else None


def recent_favourite_entry(favourite_id: str) -> dict | None:
    """The favourite's entry among the recent stations (its latest session), if it has one."""
    return next((entry for entry in recent_store.entries(recent_stations_folder())
                 if favourite_id and entry.get("favourite_id") == favourite_id), None)


def add_current_mix_item(cache_path: str, label: str = "Current mix", playing: bool = False) -> None:
    """ "Current mix": the newest mix, named by its seed until it is saved (on the first screen while it plays,
    else in Mix mode). label "Playing mix": a saved mix that plays and is not the current mix. playing: on the
    first screen, with the red playing icon."""
    tracks = load_mix_by_cache_path(cache_path)
    meta = get_saved_mix_metadata(cache_path, tracks)
    item = xbmcgui.ListItem(label=label, offscreen=True)
    apply_music_metadata(item, label)
    apply_saved_mix_info_metadata(item, cache_path)
    set_item_icon(item, media_icon(PLAYING_ICON) if playing else CURRENT_MIX_ICON)
    item.setProperty("IsPlayable", "false")
    set_second_line(item, plain(current_mix_status(meta, tracks)))
    item.addContextMenuItems(mix_context_menu(cache_path, playing=playing, recent=recent_mix_entry(cache_path)))
    add_directory_item(HANDLE, build_saved_browse_url(cache_path), item, isFolder=True)


def add_current_station_item(state: dict) -> None:
    """The first screen's "Current station" while a station plays: what it plays; it opens the station's
    information (as the Info key on the Radio entries does)."""
    label = "Current station"
    item = xbmcgui.ListItem(label=label, offscreen=True)
    apply_music_metadata(item, label)
    set_item_icon(item, media_icon(PLAYING_ICON))
    background = station_fanart(state)
    if background:
        item.setArt({"fanart": background})
    item.setProperty("IsPlayable", "false")
    set_second_line(item, plain(current_station_status(state)))
    set_station_info_action(item)
    favourite = find_radio_favourite(favourite_id=str(state["favourite_id"])) if state.get("favourite_id") else None
    item.addContextMenuItems(station_context_menu(playing=True, favourite=favourite, info={"action": "radio_info"}))
    add_directory_item(HANDLE, addon_url(action="radio_info"), item, isFolder=False)


def add_mix_entry(cache_path: str, label: str, where: str, playing: bool = False) -> None:
    try:
        add_current_mix_item(cache_path, label, playing)
    except Exception as exc:
        log_general(f"{label} {cache_path!r} could not be listed in {where}: {exc}", xbmc.LOGWARNING)


def add_playing_entries() -> None:
    """What plays decides the first screen: a mix ("Current mix", or "Playing mix" for a saved one that is not the
    current mix), a station ("Current station"), or neither: then the current mix is in Mix mode only."""
    current_mix = get_current_mix_cache_path()
    playing_mix, share, coverage = match_playing_mix()
    if radio_phase() == "playing":
        add_current_station_item(get_radio_state())
        status = f"playing the station {station_name(get_radio_state()) or get_radio_state().get('seed')!r}"
    elif playing_mix:
        add_mix_entry(playing_mix, "Current mix" if playing_mix == current_mix else "Playing mix", "the first screen",
                      playing=True)
        status = (f"playing the {'current' if playing_mix == current_mix else 'saved'} mix {playing_mix!r} "
                  f"({share:.0%} of the playlist is in the mix, {coverage:.0%} of the mix in the playlist)")
    else:
        status = "no mix or station playing" + (f"; the current mix {current_mix!r} is in Mix mode" if current_mix else "")
    log_general(f"First screen: {status}.")


def show_root() -> None:
    xbmcplugin.setPluginCategory(HANDLE, ADDON_NAME)
    xbmcplugin.setContent(HANDLE, "files")
    keep_second_lines()

    generate_label = "Generate mix from playing audio"
    generate_item = xbmcgui.ListItem(label=generate_label, offscreen=True)
    apply_music_metadata(generate_item, generate_label)
    set_item_icon(generate_item, media_icon("generate"))
    generate_item.setProperty("IsPlayable", "false")
    add_directory_item(
        HANDLE,
        addon_url(action="generate_current_mix"),
        generate_item,
        # An action, not a folder: the dialog, the mix and its start happen while Kodi waits for no listing (F49).
        isFolder=False,
    )

    add_playing_entries()

    # Mix mode and Radio mode are alike: each scans snippets and holds its keepers (saved mixes, favourite stations).
    mix_mode_item = xbmcgui.ListItem(label="Mix mode", offscreen=True)
    apply_music_metadata(mix_mode_item, "Mix mode")
    set_item_icon(mix_mode_item, discovery_icon())
    if discovery_fanart():
        mix_mode_item.setArt({"fanart": discovery_fanart()})
    set_second_line(mix_mode_item, plain(discovery_status()))
    add_directory_item(
        HANDLE,
        addon_url(action="mix_mode"),
        mix_mode_item,
        isFolder=True,
    )

    radio_item = xbmcgui.ListItem(label="Radio mode", offscreen=True)
    apply_music_metadata(radio_item, "Radio mode")
    set_item_icon(radio_item, radio_icon())
    radio_background_image = radio_background(get_radio_state(), radio_phase())
    if radio_background_image:
        radio_item.setArt({"fanart": radio_background_image})
    set_second_line(radio_item, plain(radio_status()))
    set_station_info_action(radio_item)
    add_directory_item(
        HANDLE,
        addon_url(action="radio_mode"),
        radio_item,
        isFolder=True,
    )

    settings_item = xbmcgui.ListItem(label="Settings", offscreen=True)
    apply_music_metadata(settings_item, "Settings")
    set_item_icon(settings_item, media_icon("settings"))
    settings_item.setProperty("IsPlayable", "false")
    add_directory_item(
        HANDLE,
        addon_url(action="open_settings", nonce=new_nonce()),
        settings_item,
        # An action, not a folder: Kodi runs it without expecting a directory listing.
        isFolder=False,
    )

    end_directory(HANDLE, cacheToDisc=False)


def add_discovery_run_action_item(label: str, action: str) -> None:
    item = xbmcgui.ListItem(label=label, offscreen=True)
    apply_music_metadata(item, label)
    item.setProperty("IsPlayable", "false")
    add_directory_item(
        HANDLE,
        run_plugin_url(action=action, nonce=new_nonce()),
        item,
        isFolder=False,
    )


def add_discovery_action_item(label: str, action: str, icon: str = "", fanart: str = "") -> None:
    # Actions, not folders, as Radio mode's: Kodi runs them without waiting for a listing, so a screen change while
    # they work can't leave the add-on calling into a folder request Kodi has given up (F8, F14, F49). The same URL
    # every time (no nonce): when the screen is redrawn, Kodi finds the focused item by its URL and keeps the focus.
    item = xbmcgui.ListItem(label=label, offscreen=True)
    apply_music_metadata(item, label)
    if icon:
        set_item_icon(item, media_icon(icon))
    if fanart:  # every entry: skins show the focused entry's
        item.setArt({"fanart": fanart})
    item.setProperty("IsPlayable", "false")
    add_directory_item(HANDLE, addon_url(action=action), item, isFolder=False)


def add_saved_mixes_folder(fanart: str = "") -> None:
    """Mix mode's "Saved mixes (24)", like Radio mode's "Favourite stations (5)" (listed with none too: it says so)."""
    count = len(list_saved_mix_cache_paths())
    label = f"Saved mixes ({count})" if count else "Saved mixes"
    item = xbmcgui.ListItem(label=label, offscreen=True)
    apply_music_metadata(item, label)
    set_item_icon(item, SKIN_FOLDER_ICON)  # a folder of mixes: the skin's own folder icon
    if fanart:  # while Discovery plays: its background, like the screen's other entries
        item.setArt({"fanart": fanart})
    add_directory_item(HANDLE, addon_url(action="saved_mixes"), item, isFolder=True)


def show_mix_mode_menu() -> None:
    """Discovery's actions and the saved mixes, as Radio mode has its scan actions and the favourite stations."""
    state = get_discovery_state()
    active = bool(state.get("enabled"))

    title = f"{ADDON_NAME} mix mode"
    if active:
        current = str(state.get("current_label") or state.get("current_song") or "").strip()
        if current:
            title = f"Discovery mode: {current}"
        else:
            title = "Discovery mode: active"

    xbmcplugin.setPluginCategory(HANDLE, title)
    xbmcplugin.setContent(HANDLE, "files")
    keep_second_lines()  # the current mix's
    fanart = discovery_fanart() if active else ""
    if fanart:
        xbmcplugin.setPluginFanart(HANDLE, image=fanart)

    current_mix = get_current_mix_cache_path()
    if current_mix and current_mix != playing_mix_cache_path():  # a playing one is on the first screen
        add_mix_entry(current_mix, "Current mix", "Mix mode")
    if active:
        add_discovery_action_item("Create mix from current discovery song", "discovery_mix_current", icon="generate",
                                  fanart=fanart)
        add_discovery_action_item("Skip to next discovery song", "discovery_next", icon="skip", fanart=fanart)
        add_discovery_action_item("Stop discovery mode", "discovery_stop", icon="stop", fanart=fanart)
    else:  # it scans through snippets, like the radio: the same icon
        add_discovery_action_item("Start discovery mode", "discovery_start", icon="searching")
    add_saved_mixes_folder(fanart)
    add_recent_mixes_folder(fanart)

    end_directory(HANDLE, cacheToDisc=False)


def start_discovery_mode() -> None:
    begin_discovery_playback()
    notify("Discovery mode started.")
    replace_with_mix_mode_menu()


def begin_discovery_playback(owner: str = "") -> dict:
    """Start Discovery snippet playback. owner "radio" marks the radio's tuning phase."""
    state = get_discovery_state()
    state.update({
        "owner": owner,
        "enabled": False,
        "startup_in_progress": True,
        "started_ts": int(time.time()),
        "stopped_ts": 0,
        "excerpt_seconds": get_radio_excerpt_seconds() if owner == "radio" else get_discovery_excerpt_seconds(),
        "offset_percent": get_radio_offset_percent() if owner == "radio" else get_discovery_offset_percent(),
        "stop_reason": "",
        "resume_allowed": True,
        "current_started_ts": 0,
        "current_song": "",
        "current_label": "",
        "current_playlist_position": -1,
        "queue": [],
        "last_error": "",
    })
    save_discovery_state(state)

    state = start_discovery_playlist_direct(state)

    log_discovery(
        f"Discovery mode: UI completed direct playlist start. state_path={discovery_state_path()}",
        xbmc.LOGINFO,
    )
    return state

def stop_discovery_mode() -> None:
    end_discovery_playback()
    notify("Discovery mode stopped.")
    replace_with_mix_mode_menu()


def end_discovery_playback(reason: str = "manual_stop") -> None:
    state = get_discovery_state()
    state["enabled"] = False
    state["stopped_ts"] = int(time.time())
    state["stop_reason"] = reason
    state["resume_allowed"] = False
    state["startup_in_progress"] = False
    state["next_requested"] = False
    state["next_reason"] = ""
    save_discovery_state(state)
    try:
        xbmc.Player().stop()
    except Exception:
        pass

    try:
        get_music_playlist().clear()
    except Exception:
        pass

# --- Radio mode ------------------------------------------------------------------------------
# Like a vintage radio set: "Scan stations" plays random snippets (Discovery playback), "Skip station"
# moves on, "Pick this station" locks onto the current song. The station is an endless mix with the configured mix
# parameters; the service plays it, tops it up from the last queued song and stops it on the
# player's Stop.


def radio_state_path() -> str:
    return os.path.join(get_profile_dir(), "radio_mode_state.json")


def get_radio_state() -> dict:
    return load_json_file(radio_state_path())


def save_radio_state(state: dict) -> None:
    save_json_file(radio_state_path(), state or {})


def radio_mode_url() -> str:
    return addon_url(action="radio_mode", nonce=new_nonce())


def replace_with_radio_mode_menu() -> None:
    """Show the Radio screen after an action. On the Radio screen itself a refresh, which keeps the focused entry
    (Skip station, pressed again and again while scanning); elsewhere the Radio screen in place of the list."""
    try:
        folder = xbmc.getInfoLabel("Container.FolderPath") or ""
    except Exception:
        folder = ""
    try:
        if folder.startswith(f"plugin://{ADDON_ID}/") and "action=radio_mode" in folder:
            xbmc.executebuiltin("Container.Refresh")
        else:
            xbmc.executebuiltin(f"Container.Update({radio_mode_url()},replace)")
    except Exception as exc:
        log_radio(f"Radio mode: could not show the Radio screen: {exc}", xbmc.LOGWARNING)


def radio_phase() -> str:
    phase = str(get_radio_state().get("phase") or "off")
    return phase if phase in ("seeking", "playing") else "off"


# The Radio screen's icons, by action: the same as Discovery's for the same things (scan, skip, stop).
RADIO_ACTION_ICONS = {
    "radio_on": "searching", "radio_retune": "searching", "radio_play": "playing", "radio_tune": "skip",
    "radio_stop": "stop", "radio_info": "info", "radio_save_favourite": "favourite",
}


RADIO_SCREEN_ART = {"fanart": ""}  # the background of the Radio screen being listed


def add_radio_action_item(label: str, action: str) -> None:
    # Actions, not folders: Kodi runs them without expecting a directory listing. The same URL every time (no
    # nonce): when the screen is redrawn (while scanning, with every snippet), Kodi keeps the focus on the item.
    item = xbmcgui.ListItem(label=label, offscreen=True)
    apply_music_metadata(item, label)
    if action in RADIO_ACTION_ICONS:
        set_item_icon(item, media_icon(RADIO_ACTION_ICONS[action]))
    if RADIO_SCREEN_ART.get("fanart"):
        item.setArt({"fanart": RADIO_SCREEN_ART["fanart"]})
    item.setProperty("IsPlayable", "false")
    set_station_info_action(item)
    add_directory_item(HANDLE, addon_url(action=action), item, isFolder=False)


def set_station_info_action(item: xbmcgui.ListItem) -> None:
    """While a station plays, the Info key on the Radio entries opens its information."""
    if radio_phase() == "playing":
        item.setProperty("MusicIP.InfoAction", addon_url(action="radio_info"))


def show_radio_mode_menu() -> None:
    state = get_radio_state()
    phase = radio_phase()

    if phase == "seeking":
        current = str(get_discovery_state().get("current_label") or "").strip()
        title = f"Radio: scanning - {current}" if current else "Radio: scanning"
    elif phase == "playing":
        current = str(state.get("current_label") or "").strip()
        name = station_name(state)
        title = f"Radio: {name}" if name else (f"Radio: {current}" if current else "Radio: playing")
    else:
        title = f"{ADDON_NAME} radio"

    xbmcplugin.setPluginCategory(HANDLE, title)
    xbmcplugin.setContent(HANDLE, "files")
    background = radio_background(state, phase)
    if background:
        xbmcplugin.setPluginFanart(HANDLE, image=background)
    RADIO_SCREEN_ART["fanart"] = background

    if phase == "seeking":
        add_radio_action_item("Pick this station", "radio_play")
        add_radio_action_item("Skip station", "radio_tune")
        add_radio_action_item("Stop radio", "radio_stop")
    elif phase == "playing":
        add_radio_action_item("Scan again", "radio_retune")
        add_radio_action_item("Station information", "radio_info")
        if not state.get("favourite_id"):
            add_radio_action_item("Save as favourite station", "radio_save_favourite")
        add_radio_favourites_folder()
        add_recent_stations_folder()
        add_radio_action_item("Stop radio", "radio_stop")
    else:
        add_radio_action_item("Scan stations", "radio_on")
        add_radio_favourites_folder()
        add_recent_stations_folder()

    end_directory(HANDLE, cacheToDisc=False)


def begin_radio_tuning() -> bool:
    """Tune through random snippets, as in Discovery mode. False if no snippets could be played."""
    now = int(time.time())
    remember_playing_station("scan_again")  # the scan replaces the playing station's state
    started_ts = int(get_radio_state().get("started_ts") or 0) if radio_phase() != "off" else 0
    save_radio_state({"phase": "seeking", "started_ts": started_ts or now, "tuning_started_ts": now, "stop_reason": ""})
    discovery = begin_discovery_playback(owner="radio")
    if not discovery.get("enabled"):
        save_radio_state({"phase": "off", "stopped_ts": int(time.time()), "stop_reason": "tuning_failed"})
        return False
    return True


def turn_radio_on() -> None:
    if begin_radio_tuning():
        notify("Scanning stations.")
    replace_with_radio_mode_menu()


def change_radio_station() -> None:
    """Leave the playing station and tune again."""
    if radio_phase() != "playing":
        replace_with_radio_mode_menu()
        return
    if begin_radio_tuning():
        notify("Scanning stations.")
    replace_with_radio_mode_menu()


def tune_radio() -> None:
    if radio_phase() != "seeking":
        replace_with_radio_mode_menu()
        return
    if skip_discovery_song() is None:
        notify("No other station found yet. Try again in a moment.", xbmcgui.NOTIFICATION_WARNING)
    replace_with_radio_mode_menu()


def start_radio() -> None:
    """Lock onto the current snippet: an endless mix with the configured mix parameters, no dialog."""
    if radio_phase() != "seeking":
        replace_with_radio_mode_menu()
        return

    seed = str(get_discovery_state().get("current_song") or "").strip()
    if not seed:
        try:
            seed = get_current_seed_song()
        except Exception:
            seed = ""
    if not seed:
        notify("No song is playing to start the radio from.", xbmcgui.NOTIFICATION_WARNING)
        replace_with_radio_mode_menu()
        return

    # Keep the current snippet playing while the sound engine builds the station.
    set_discovery_mix_dialog_hold(seed)
    if not start_radio_station(seed):
        clear_discovery_mix_dialog_hold()
    replace_with_radio_mode_menu()


def start_radio_from_song(seed: str) -> None:
    """Start a station from any song (library context menu), without tuning. Replaces Discovery or radio playback."""
    seed = str(seed or "").strip()
    if not seed:
        notify("No song was supplied to start the radio from.", xbmcgui.NOTIFICATION_ERROR)
        return
    start_radio_station(seed)


# --- A mix or a station from an album, an artist or a genre (Kodi's context menu, roadmap I57): its seed is the song
# most typical of it by sound, the one nearest the centre of its songs' sound prints (soundprint typical). The mix or
# station is then that song's, as from the song's own context menu.

COLLECTION_FILTERS = {"album": "albumid", "artist": "artistid", "genre": "genreid"}  # Kodi's DBTYPE -> its filter


def collection_songs(kind: str, dbid: int) -> list[str]:
    """The library's songs of an album, an artist or a genre (their files, each once)."""
    result = execute_jsonrpc("AudioLibrary.GetSongs", {"filter": {COLLECTION_FILTERS[kind]: int(dbid)},
                                                       "properties": ["file"]})
    files, seen = [], set()
    for song in result.get("songs") or []:
        file = str(song.get("file") or "").strip()
        if file and canonical_audio_path(file) not in seen:
            seen.add(canonical_audio_path(file))
            files.append(file)
    return files


def choose_collection_seed(kind: str, dbid: object, name: str, log=None, progress=None) -> str:
    """The seed for a mix or a station from an album, an artist or a genre: its song most typical by sound. Raises
    MusicIPError when there is none (no songs, none analysed, the sound engine not set up)."""
    log = log or log_mixing
    what = f"the {kind} {name!r}" if name else f"the {kind} {dbid}"
    try:
        dbid = int(dbid)
    except (TypeError, ValueError):
        dbid = 0
    if kind not in COLLECTION_FILTERS or dbid <= 0:
        raise MusicIPError(f"Kodi did not say which {kind or 'item'} this is.")
    if progress:
        progress(5, f"Looking up the songs of the {kind}")
    files = collection_songs(kind, dbid)
    if not files:
        raise MusicIPError(plain(f"{name or 'This ' + kind} has no songs in the library."))
    if len(files) == 1:
        log(f"Seed from {what} ({kind} id {dbid}): its only song, {files[0]!r}.", xbmc.LOGINFO)
        return files[0]
    if progress:
        progress(15, f"Finding the song most typical of the {kind}")
    try:
        answer = soundprint.typical(soundprint_data(), kodi_userdata(), files)
    except soundprint.SoundprintError as exc:
        log(f"Seed from {what} ({kind} id {dbid}, {len(files)} songs): the sound engine found none ({exc.kind}): "
            f"{exc}", xbmc.LOGWARNING)
        if exc.kind == soundprint.NOT_ANALYSED:
            raise MusicIPError(plain(f"None of the {len(files)} songs of {name or 'this ' + kind} has a sound print "
                                     f"yet.")) from exc
        if exc.kind == soundprint.NOT_SET_UP:
            raise MusicIPError(f"{exc} {SOUND_ENGINE_SETUP_HINT}") from exc
        raise MusicIPError(str(exc)) from exc
    seed = str(answer["seed"])
    log(f"Seed from {what} ({kind} id {dbid}): {seed!r}, the most typical by sound of its {len(files)} songs "
        f"({answer.get('analysed', 0)} with a sound print; similarity to their centre {answer.get('similarity')}; "
        f"{answer.get('seconds', 0)} s).", xbmc.LOGINFO)
    return seed


def open_collection_mix(kind: str, dbid: object, name: str, size: int) -> None:
    """ "Create Incipit mix" on an album, an artist or a genre: the mix of its most typical song, opened as from the
    song's context menu."""
    try:
        with BackgroundProgress(plain(f"Mix from {name or kind}")) as progress:
            seed = choose_collection_seed(kind, dbid, name, progress=progress)
    except MusicIPError as exc:
        notify(str(exc), xbmcgui.NOTIFICATION_WARNING)
        return
    notify(plain(f"Mix from {name or kind}: {radio_seed_label(seed)}"))
    xbmc.executebuiltin(f"ActivateWindow(Music,{build_browse_url(seed, max(1, int(size or get_playlist_size())))},return)")


def start_collection_radio(kind: str, dbid: object, name: str) -> None:
    """ "Start Incipit radio" on an album, an artist or a genre: a station from its most typical song."""
    try:
        with BackgroundProgress(plain(f"Radio from {name or kind}")) as progress:
            seed = choose_collection_seed(kind, dbid, name, log=log_radio, progress=progress)
    except MusicIPError as exc:
        notify(str(exc), xbmcgui.NOTIFICATION_WARNING)
        return
    start_radio_station(seed)


def start_radio_station(seed: str, favourite: dict | None = None, vary_opener: bool = False) -> bool:
    """Play an endless mix seeded with seed, using the configured mix parameters. False on failure.
    With the checks the station starts with one refill's worth ("Songs per refill"), so it soon starts to meander;
    otherwise with the mix size. A station picked from a song that is a
    favourite (or started from one) is that favourite: it keeps the favourite's name.
    vary_opener (a favourite played from its list): it doesn't open with its recent openers (open_radio_station).
    A progress bar ("Opening <station>...") shows the steps until the music plays."""
    favourite = favourite or find_radio_favourite(seed=seed)
    name = favourite_title(favourite) if favourite else radio_seed_label(seed)
    with BackgroundProgress(plain(f"Opening {name}...")) as progress:
        return open_radio_station(seed, favourite, progress, vary_opener=vary_opener)


def radio_seed_label(seed: str) -> str:
    """"Artist - Title" of a station's picked song (from the library), else its file name."""
    try:
        metadata = get_track_metadata(seed, allow_live_lookup=True, include_player_metadata=False)
    except Exception:
        metadata = {}
    artist, title = metadata.get("artist"), str(metadata.get("title") or "").strip()
    artist = ", ".join(artist) if isinstance(artist, list) else str(artist or "").strip()
    return f"{artist} - {title}" if artist and title else title or path_to_label(seed)


def describe_station_start(params: dict, favourite: dict | None, assisted: bool, batch: int = 0) -> str:
    """A starting station's mix parameters and AI settings, for the log."""
    station = f"favourite {favourite.get('name', '')!r} ({favourite.get('id', '')})" if favourite else "new station"
    mix = f"size {params.get('size')}, {describe_mix_parameters(compact_mix_generation_parameters(params))}"
    if not assisted:
        return f"{station} | mix: {mix} | checks: off"
    settings = favourite_settings(favourite)
    source = {key: "favourite's own" if key in settings else "setting" for key in ("openness", "drift", "perspective")}
    openness = station_setting_index(settings, "openness")
    limit, borderline = get_station_strictness(settings)
    drift = max(0, min(2, station_setting_index(settings, "drift")))
    half_life = get_radio_drift_half_life(settings)
    return (f"{station} | mix: {mix} | checks: on, {ai_choice_text()} | Character {mix_openness_label(openness)} ({source['openness']}; "
            f"limit {limit}) | Intent: borderline {'accepted' if borderline else 'rejected'} | drift {RADIO_DRIFT_LABELS[drift]} "
            f"({source['drift']}; {f'half-life {half_life} songs' if half_life else 'no drift'}) | {batch} songs per "
            f"refill | perspective {perspective_label(station_setting_index(settings, 'perspective'))} "
            f"({source['perspective']})")


def open_radio_station(seed: str, favourite: dict | None, progress, vary_opener: bool = False) -> bool:
    """vary_opener (a favourite played from its list): the station opens with the songs its previous start chose
    and checked in advance for it (next_openers: judged against the picked song's description, so no song plays
    unchecked; the picked song first among them when it didn't open one of the last RECENT_OPENERS starts), then the
    picked song's mix without the picked song; without such songs, with the picked song. The
    picked song stays the station's song all the same (what it is about, the checks' reference)."""
    batch = get_radio_batch_size()
    size = batch if mix_assist_for_radio() else get_playlist_size()
    settings = favourite_settings(favourite)
    years = station_years(seed, settings, favourite_intent(favourite))
    openers, why = next_openers(favourite) if vary_opener else ([], "")
    if favourite:
        log_radio(f"Radio mode: favourite {favourite_title(favourite)!r} starts; "
                  + (f"\"Vary first song\" {opener_level_text(settings)}; it opens with the {len(openers)} song(s) its "
                     f"previous start chose and checked in advance for it "
                     f"({format_sidecar_ts(favourite.get('next_openers_ts'))}): "
                     f"{[opener_label(entry) for entry in openers]!r}; the picked song's mix follows, without the "
                     f"picked song." if openers else
                     f"it opens with the picked song ({why})." if vary_opener else
                     "it opens with the picked song ("
                     + ("\"Vary first song\" is Off)." if not station_varies_opener(settings) else
                        "started from that song)."))
                  + (f" Its recent openers (the latest last): {[opener_label(entry) for entry in recent_openers(favourite)]!r}"
                     if recent_openers(favourite) else ""))
    params = radio_mix_parameters(size, settings, years)
    first = [str(entry["file"]) for entry in openers]
    try:
        tracks = fetch_mix(seed, size, params, progress=progress, **({"leave_out": first} if first else {}))
        if first:
            tracks = first + [track for track in tracks
                              if not same_track(track, seed) and not any(same_track(track, song) for song in first)]
    except Exception as exc:
        notify(f"Radio could not start: {exc}", xbmcgui.NOTIFICATION_ERROR)
        log_radio(f"Radio mode: start failed for seed {seed!r}: {exc}", xbmc.LOGERROR)
        return False

    end_discovery_for_station()
    remember_playing_station("replaced")  # the new station replaces the playing one's state

    # Look songs up in the library: a station's songs are mostly new to the metadata cache (labels need artists).
    progress(75, "Looking up the songs")
    metadata_list = collect_mix_track_metadata(tracks, allow_live_lookup=True, include_player_metadata=False)
    now = int(time.time())
    previous = get_radio_state()
    started_ts = int(previous.get("started_ts") or 0) if radio_phase() != "off" else 0
    queue = [
        {"file": track, "label": format_mix_track_label(track, metadata, 0)}
        for track, metadata in zip(tracks, metadata_list)
    ]
    for entry in queue[:len(first)]:  # judged against the picked song's description already: the start check keeps them
        entry.update(checked=True, opener=True)
    assisted = mix_assist_for_radio()
    picked = queue[0]["label"] if same_track(tracks[0], seed) else \
        str((favourite or {}).get("seed_label") or radio_seed_label(seed))
    started_event = {
        "kind": "started", "ts": now, "seed": picked,
        # The songs it opened with, chosen and checked in advance by the favourite's previous start; else why not.
        **({"openers": [entry["label"] for entry in queue[:len(first)]]} if first else {}),
        **({"openers_why": why} if why else {}),
        "parameters": describe_mix_parameters(compact_mix_generation_parameters(params)),
        "assisted": assisted,
        "openness": mix_openness_label(station_setting_index(favourite_settings(favourite), "openness")),
        "drift": RADIO_DRIFT_LABELS[max(0, min(2, station_setting_index(favourite_settings(favourite), "drift")))],
        "perspective": perspective_label(station_setting_index(favourite_settings(favourite), "perspective")),
        "batch": batch,
    }
    state = {
        "recent_id": new_recent_id(),  # its own among the recent stations, kept when it is resumed
        "events": [started_event],
        "batch": batch,  # songs per refill for this station (station_batch_size)
        # What its songs are chosen with; the service follows changes at once (follow_station_settings).
        "applied_settings": station_settings_now(favourite_settings(favourite), assisted),
        "played": 1,
        "phase": "playing",
        "started_ts": started_ts or now,
        "playing_started_ts": now,
        "seed": seed,
        "seeds": [seed],
        "favourite_id": (favourite or {}).get("id", ""),
        "name": (favourite or {}).get("name", ""),
        "settings": favourite_settings(favourite),
        # A favourite plays as it was saved: what its picked song is about, as described then, from the start (the
        # start check judges against it instead of asking the AI again).
        "intent": favourite_intent(favourite),
        "saved_intent": favourite_intent(favourite),
        "queue": queue,
        "seen": [normalize_track_identity(track) for track in tracks],
        "current_position": 0,
        "current_song": tracks[0],
        "current_label": queue[0]["label"],
        "opener": {"file": tracks[0], "label": queue[0]["label"]},  # what it opened with (recent_openers)
        "stop_reason": "",
        "ui_refresh_requested": True,
    }
    save_radio_state(state)

    progress(90, "Starting playback")
    try:
        play_tracks_as_music_playlist(tracks, metadata_list, numbered=False, station=True)
        enqueue_metadata_refresh_for_tracks(tracks, metadata_list=metadata_list, reason_context="radio")
    except Exception as exc:
        save_radio_state({"phase": "off", "stopped_ts": int(time.time()), "stop_reason": "playback_failed"})
        notify(f"Radio could not start: {exc}", xbmcgui.NOTIFICATION_ERROR)
        log_radio(f"Radio mode: playback failed: {exc}", xbmc.LOGERROR)
        return False

    log_radio(f"Radio mode: started from {seed!r} with {len(tracks)} song(s)"
              + (f", opening with {tracks[0]!r} ({queue[0]['label']})." if not same_track(tracks[0], seed) else "."),
              xbmc.LOGINFO)
    log_radio(f"Radio mode: station parameters: {describe_station_start(params, favourite, assisted, batch)}",
              xbmc.LOGINFO)
    if favourite:
        opened = [{"file": entry["file"], "label": entry["label"]} for entry in queue[:max(1, len(first))]]
        recent = note_start_openers(str(favourite.get("id") or ""), opened, used_advance=bool(first))
        log_radio(f"Radio mode: favourite {favourite_title(favourite)!r} notes what it opened with"
                  + (" (the songs chosen in advance are used up; this start chooses the next ones once its first "
                     "songs are checked)" if first else "")
                  + f"; the songs its last {RECENT_OPENERS} starts opened with, which the next choice leaves out (the "
                    f"latest last): {[opener_label(entry) for entry in recent]!r}")
    remember_station(state, "started")
    notify(plain(f"Playing {favourite_title(favourite)}.") if favourite else "Station picked.")
    return True


def end_discovery_for_station(reason: str = "radio_started") -> None:
    """A station (new or resumed) or a resumed mix replaces Discovery's snippets (the radio's tuning or a separate
    Discovery session)."""
    discovery = get_discovery_state()
    if discovery.get("enabled") or discovery.get("mix_dialog_active"):
        discovery.update({
            "enabled": False,
            "stopped_ts": int(time.time()),
            "stop_reason": reason,
            "resume_allowed": False,
            "startup_in_progress": False,
            "mix_dialog_active": False,
            "mix_dialog_seed": "",
            "mix_dialog_started_ts": 0,
            "mix_dialog_excerpt_seconds": 0,
        })
        save_discovery_state(discovery)


def end_playing_station(reason: str) -> None:
    """The add-on replaces a playing station's playlist (a mix): the station ends, as service.end_radio ends it (the
    service would end it too, at its next look, for the songs that aren't the station's)."""
    if radio_phase() != "playing":
        return
    state = get_radio_state()
    remember_station(state, reason, final=True)  # before it forgets what its checks turned down: a resume keeps it
    state.pop("rejected", None)
    state.pop("rejected_with", None)
    now = int(time.time())
    state.update({"phase": "off", "stopped_ts": now, "stop_reason": reason, "ui_refresh_requested": True,
                  "ui_refresh_ts": now})
    save_radio_state(state)
    log_radio(f"Radio mode stopped: {reason}. Station {state.get('name') or ''!r}, played "
              f"{int(state.get('played') or 0)} song(s).")


def stop_radio() -> None:
    phase = radio_phase()
    remember_playing_station("manual_stop")
    if phase == "seeking":
        end_discovery_playback(reason="radio_stopped")
    elif phase == "playing":
        try:
            xbmc.Player().stop()
        except Exception:
            pass
        try:
            get_music_playlist().clear()
        except Exception:
            pass

    state = get_radio_state()
    state.update({"phase": "off", "stopped_ts": int(time.time()), "stop_reason": "manual_stop"})
    save_radio_state(state)
    if phase != "off":
        notify("Radio stopped.")
    replace_with_radio_mode_menu()


def get_current_music_playlist_position(default: int = -1) -> int:
    try:
        result = execute_jsonrpc("Player.GetProperties", {"playerid": 0, "properties": ["position"]})
        return int(result.get("position"))
    except Exception:
        return default


def set_discovery_mix_dialog_hold(seed: str) -> dict:
    state = get_discovery_state()
    now = int(time.time())
    excerpt_seconds = int(state.get("excerpt_seconds") or get_discovery_excerpt_seconds())
    state.update({
        "mix_dialog_active": True,
        "mix_dialog_seed": seed,
        "mix_dialog_started_ts": now,
        "mix_dialog_excerpt_seconds": excerpt_seconds,
        "next_requested": False,
        "next_reason": "",
        "pending_player_stop": False,
        "pending_player_stop_reason": "",
    })
    save_discovery_state(state)
    log_discovery(
        f"Discovery mode: mix dialog hold started for seed={seed!r}, "
        f"excerpt_seconds={excerpt_seconds}.",
        xbmc.LOGINFO,
    )
    return state


def clear_discovery_mix_dialog_hold(skip_if_elapsed: bool = False) -> None:
    state = get_discovery_state()
    now = int(time.time())

    try:
        started_ts = int(state.get("mix_dialog_started_ts") or 0)
    except Exception:
        started_ts = 0

    try:
        excerpt_seconds = int(
            state.get("mix_dialog_excerpt_seconds")
            or state.get("excerpt_seconds")
            or get_discovery_excerpt_seconds()
        )
    except Exception:
        excerpt_seconds = get_discovery_excerpt_seconds()

    elapsed = max(0, now - started_ts) if started_ts > 0 else 0

    state["mix_dialog_active"] = False
    state["mix_dialog_seed"] = ""
    state["mix_dialog_started_ts"] = 0
    state["mix_dialog_excerpt_seconds"] = 0
    state["next_requested"] = False
    state["next_reason"] = ""
    state["pending_player_stop"] = False
    state["pending_player_stop_reason"] = ""

    if not state.get("enabled"):
        save_discovery_state(state)
        return

    if skip_if_elapsed and elapsed >= excerpt_seconds:
        position = get_current_music_playlist_position(state.get("current_playlist_position", -1))
        if position < 0:
            try:
                position = int(state.get("current_playlist_position") or 0)
            except Exception:
                position = 0

        target_pos = position + 1
        queue = state.get("queue")
        if isinstance(queue, list) and target_pos < len(queue):
            try:
                execute_jsonrpc("Player.GoTo", {"playerid": 0, "to": target_pos})
                log_discovery(
                    f"Discovery mode: mix dialog was open {elapsed}s >= {excerpt_seconds}s; "
                    f"skipping directly to playlist position {target_pos}.",
                    xbmc.LOGINFO,
                )
                update_discovery_state_for_playlist_position(state, target_pos)
                return
            except Exception as exc:
                log_discovery(f"Discovery mode: mix dialog cancel skip failed: {exc}", xbmc.LOGWARNING)

    # Dialog was shorter than the excerpt length, or direct skip failed:
    # keep current_started_ts unchanged so the Discovery timer continues as if
    # the dialog had never been opened.
    save_discovery_state(state)
    log_discovery(
        f"Discovery mode: mix dialog hold cleared after {elapsed}s; "
        f"continuing existing excerpt timer.",
        xbmc.LOGINFO,
    )



def update_discovery_state_for_playlist_position(state: dict, position: int) -> dict:
    queue = state.get("queue")
    if not isinstance(queue, list):
        return state

    try:
        position = int(position)
    except Exception:
        return state

    if position < 0 or position >= len(queue):
        return state

    entry = queue[position]
    file_path = str(entry.get("file") or "")
    if not file_path:
        return state

    now = int(time.time())
    state.update({
        "enabled": True,
        "startup_in_progress": False,
        "current_playlist_position": position,
        "current_song": file_path,
        "current_label": str(entry.get("label") or path_to_label(file_path)),
        "current_started_ts": now,
        "current_offset_seconds": int(entry.get("offset") or 0),
        "current_duration_seconds": int(entry.get("duration") or 0),
        "current_startoffset_requested": bool(int(entry.get("offset") or 0) > 0),
        "current_seek_confirmed": False,
        "next_requested": False,
        "next_reason": "",
        "pending_player_stop": False,
        "pending_player_stop_reason": "",
        "playlist_change_pending": False,
        "mix_dialog_active": False,
        "mix_dialog_seed": "",
        "mix_dialog_started_ts": 0,
        "mix_dialog_excerpt_seconds": 0,
        "last_ui_next_ts": now,
        "last_error": "",
    })
    save_discovery_state(state)
    log_discovery(
        f"Discovery mode: UI updated state for playlist position {position}, "
        f"label={state.get('current_label')!r}.",
        xbmc.LOGINFO,
    )
    return state


def discovery_next_track() -> None:
    if skip_discovery_song() is None:
        notify("No buffered next discovery song available yet.", xbmcgui.NOTIFICATION_WARNING)
        replace_with_mix_mode_menu()
        return
    notify("Discovery mode: skipping to next song.")
    replace_with_mix_mode_menu()


def skip_discovery_song() -> bool | None:
    """Jump to the next buffered snippet. None if no next snippet is buffered yet."""
    try:
        state = get_discovery_state()
        raw_pos = state.get("current_playlist_position")
        pos = int(raw_pos) if raw_pos is not None else 0
        target_pos = pos + 1

        queue = state.get("queue")
        if isinstance(queue, list) and target_pos >= len(queue):
            return None

        execute_jsonrpc("Player.GoTo", {"playerid": 0, "to": target_pos})
        log_discovery(f"Discovery mode: UI requested direct Player.GoTo({target_pos}).", xbmc.LOGINFO)
        update_discovery_state_for_playlist_position(state, target_pos)
        return True
    except Exception as exc:
        log_discovery(f"Discovery mode: UI direct next failed: {exc}", xbmc.LOGWARNING)
        return False

def discovery_mix_from_current() -> None:
    state = get_discovery_state()
    seed = str(state.get("current_song") or "").strip()

    if not seed:
        try:
            seed = get_current_seed_song()
        except Exception:
            seed = ""

    if not seed:
        notify("No discovery song is currently available.", xbmcgui.NOTIFICATION_WARNING)
        replace_with_mix_mode_menu()
        return

    # Capture the seed immediately, then put the Discovery service into a
    # temporary hold. Playback continues, but excerpt-based auto-skip is paused.
    set_discovery_mix_dialog_hold(seed)
    size = get_playlist_size()

    try:
        tracks = fetch_mix_confirmed(seed, size)
    except MusicIPError as exc:
        notify(str(exc), xbmcgui.NOTIFICATION_WARNING if "cancelled" in str(exc).lower() else xbmcgui.NOTIFICATION_ERROR)
        log_discovery(str(exc), xbmc.LOGERROR)
        clear_discovery_mix_dialog_hold(skip_if_elapsed=True)
        replace_with_mix_mode_menu()
        return
    except Exception as exc:
        notify(str(exc), xbmcgui.NOTIFICATION_ERROR)
        log_discovery(f"Discovery mix generation failed: {exc}", xbmc.LOGERROR)
        clear_discovery_mix_dialog_hold(skip_if_elapsed=True)
        replace_with_mix_mode_menu()
        return

    stop_state = get_discovery_state()
    stop_state["enabled"] = False
    stop_state["stopped_ts"] = int(time.time())
    stop_state["stop_reason"] = "mix_from_discovery_song"
    stop_state["resume_allowed"] = False
    stop_state["startup_in_progress"] = False
    stop_state["mix_dialog_active"] = False
    stop_state["mix_dialog_seed"] = ""
    stop_state["mix_dialog_started_ts"] = 0
    stop_state["mix_dialog_excerpt_seconds"] = 0
    save_discovery_state(stop_state)

    try:
        xbmc.Player().stop()
    except Exception:
        pass

    try:
        get_music_playlist().clear()
    except Exception:
        pass

    track_metadata_list = collect_mix_track_metadata(tracks, allow_live_lookup=False)

    try:
        cache_path = create_current_mix(seed, size, tracks, track_metadata_list=track_metadata_list)
        queue_mix_assist_for_new_mix(cache_path, tracks)
        enqueue_metadata_refresh_for_tracks(
            tracks,
            cache_path=cache_path,
            metadata_list=track_metadata_list,
            reason_context="discovery_mix_from_current",
        )
        play_tracks_as_music_playlist(tracks, track_metadata_list)
    except Exception as exc:
        notify(str(exc), xbmcgui.NOTIFICATION_ERROR)
        log_discovery(f"Discovery mix playback failed: {exc}", xbmc.LOGERROR)
        replace_with_mix_mode_menu()
        return

    notify("Discovery mode stopped. Playing generated mix.")
    try:
        xbmc.executebuiltin(f"Container.Update({build_saved_browse_url(cache_path)},replace)")
    except Exception as exc:
        log_discovery(f"Discovery mode: could not replace container with generated mix: {exc}", xbmc.LOGWARNING)
        replace_with_mix_mode_menu()

def show_saved_mixes() -> None:
    xbmcplugin.setPluginCategory(HANDLE, f"{ADDON_NAME} saved mixes")
    xbmcplugin.setContent(HANDLE, "files")

    cache_paths = list_saved_mix_cache_paths()
    if not cache_paths:
        info_label = "No saved mixes yet."
        info_item = xbmcgui.ListItem(label=info_label, offscreen=True)
        apply_music_metadata(info_item, info_label)
        add_directory_item(HANDLE, "", info_item, isFolder=False)
        end_directory(HANDLE, cacheToDisc=False)
        return

    grouped = group_saved_mixes_by_date(cache_paths)
    for date_key, group_paths in grouped:
        add_saved_mix_date_item(date_key, group_paths)

    end_directory(HANDLE, cacheToDisc=False)


def show_saved_mixes_by_date(date_key: str) -> None:
    xbmcplugin.setPluginCategory(HANDLE, f"{ADDON_NAME} saved mixes: {date_key}")
    xbmcplugin.setContent(HANDLE, "albums")  # mixes are shown as compilation albums
    keep_second_lines()

    cache_paths = list_saved_mix_cache_paths()
    grouped = dict(group_saved_mixes_by_date(cache_paths))
    selected = grouped.get(date_key, [])

    if not selected:
        info_label = "No saved mixes for this date."
        info_item = xbmcgui.ListItem(label=info_label, offscreen=True)
        apply_music_metadata(info_item, info_label)
        add_directory_item(HANDLE, "", info_item, isFolder=False)
        end_directory(HANDLE, cacheToDisc=False)
        return

    playing = playing_mix_cache_path()
    for cache_path in selected:
        try:
            add_saved_mix_item(cache_path, playing)
        except Exception as exc:
            log_mixing(f"Skipping invalid stored mix {cache_path}: {exc}", xbmc.LOGDEBUG)

    end_directory(HANDLE, cacheToDisc=False)

def generate_current_mix() -> None:
    """An action (the first screen's "Generate mix from playing audio"): no listing; what goes wrong is notified, and
    the new mix is shown with Container.Update once it plays."""
    seed = get_current_seed_song()
    if not seed:
        notify("No playing song found.", xbmcgui.NOTIFICATION_WARNING)
        return

    size = get_playlist_size()

    try:
        tracks = fetch_mix_confirmed(seed, size)
    except MusicIPError as exc:
        message = str(exc)
        cancelled = "cancelled" in message.lower()
        notify(message if cancelled else f"Mix failed: {message}",
               xbmcgui.NOTIFICATION_WARNING if cancelled else xbmcgui.NOTIFICATION_ERROR)
        log_mixing(message, xbmc.LOGERROR)
        return
    except Exception as exc:
        message = str(exc)
        notify(f"Mix failed: {message}", xbmcgui.NOTIFICATION_ERROR)
        log_mixing(f"Generate mix from playing audio failed: {message}", xbmc.LOGERROR)
        return

    track_metadata_list = collect_mix_track_metadata(tracks, allow_live_lookup=False)

    try:
        cache_path = create_current_mix(seed, size, tracks, track_metadata_list=track_metadata_list)
        queue_mix_assist_for_new_mix(cache_path, tracks)
        enqueue_metadata_refresh_for_tracks(
            tracks,
            cache_path=cache_path,
            metadata_list=track_metadata_list,
            reason_context="generate_current_mix",
        )
        play_tracks_as_music_playlist(tracks, track_metadata_list)
    except Exception as exc:
        message = str(exc)
        notify(f"Mix playback failed: {message}", xbmcgui.NOTIFICATION_ERROR)
        log_mixing(f"Generate mix playback failed: {message}", xbmc.LOGERROR)
        return

    notify("Playing generated mix.")
    try:
        xbmc.executebuiltin(f"Container.Update({build_saved_browse_url(cache_path)},replace)")
    except Exception as exc:
        log_mixing(f"Generate mix: could not replace container with generated mix: {exc}", xbmc.LOGWARNING)

def browse_mix(
    seed: str,
    size: int,
    force_refresh: bool = False,
    update_listing: bool = False,
    focus_index: int = -1,
    focus_token: str = "",
    refresh_token: str = "",
) -> None:
    """The mix of a seed song (from the library's context menu): the current mix if it is this song's, else a new
    current mix."""
    xbmcplugin.setPluginCategory(HANDLE, f"Mix: {path_to_label(seed)}")
    xbmcplugin.setContent(HANDLE, "songs")
    xbmcplugin.addSortMethod(HANDLE, xbmcplugin.SORT_METHOD_UNSORTED)

    if force_refresh and refreshed_mix_cache_path(refresh_token):
        force_refresh = False  # a redraw after the refresh
    cache_path = get_current_mix_cache_path()
    created = False
    try:
        current = get_saved_mix_metadata(cache_path) if cache_path else {}
        if force_refresh or current.get("seed") != seed or int(current.get("size") or 0) != size:
            cache_path = create_current_mix(seed, size, fetch_mix_confirmed(seed, size),
                                            refresh_token=refresh_token if force_refresh else "")
            queue_mix_assist_for_new_mix(cache_path, load_mix_by_cache_path(cache_path))
            created = True
        else:
            log_mixing("Loaded the current mix.")
        tracks = load_mix_by_cache_path(cache_path)
    except MusicIPError as exc:
        message = str(exc)
        notify(message, xbmcgui.NOTIFICATION_WARNING if "cancelled" in message.lower() else xbmcgui.NOTIFICATION_ERROR)
        log_mixing(message, xbmc.LOGERROR)
        add_error_item(f"Mix failed: {message}")
        end_directory(HANDLE, succeeded=True, updateListing=update_listing, cacheToDisc=False)
        return

    list_mix_tracks(cache_path, tracks, seed, size, update_listing, "browse_mix")
    if created and tracks:
        play_new_mix_if_idle(tracks)
    apply_pending_focus(focus_index, focus_token)


def list_mix_tracks(cache_path: str, tracks: list[str], seed: str, size: int, update_listing: bool,
                    reason_context: str) -> None:
    """The mix's tracks as the listing. A mix that isn't saved yet offers "Save mix" on each track."""
    if not tracks:
        info_label = "Mix is empty. Use Refresh mix to generate a new one."
        info_item = xbmcgui.ListItem(label=info_label, offscreen=True)
        apply_music_metadata(info_item, info_label)
        add_directory_item(HANDLE, "", info_item, isFolder=False)
    else:
        meta = get_saved_mix_metadata(cache_path, tracks)
        sidecar_map = build_sidecar_track_metadata_map(meta)
        track_metadata_list = collect_mix_track_metadata(
            tracks,
            sidecar_map=sidecar_map,
            allow_live_lookup=False,
        )
        set_mix_track_metadata_snapshot(cache_path, tracks, track_metadata_list)
        enqueue_metadata_refresh_for_tracks(
            tracks,
            cache_path=cache_path,
            metadata_list=track_metadata_list,
            reason_context=reason_context,
        )

        for index, path in enumerate(tracks):
            add_track_item(
                seed,
                size,
                index,
                path,
                cache_path=cache_path,
                metadata=track_metadata_list[index] if index < len(track_metadata_list) else None,
                unsaved=not is_mix_saved(meta),
                origin=track_origin(meta, path, seed=str(meta.get("seed") or seed)),
            )

    end_directory(HANDLE, updateListing=update_listing, cacheToDisc=False)


def browse_saved_mix(
    cache_path: str,
    force_refresh: bool = False,
    update_listing: bool = False,
    focus_index: int = -1,
    focus_token: str = "",
    refresh_token: str = "",
) -> None:
    """A stored mix: a saved one, or the current mix. Refresh mix makes a new current mix from its seed (a saved mix
    stays as it is)."""
    refreshed = refreshed_mix_cache_path(refresh_token) if force_refresh else ""
    if refreshed:  # a redraw after the refresh: its mix, not the one refreshed (which may be gone)
        cache_path, force_refresh = refreshed, False
    try:
        tracks = load_mix_by_cache_path(cache_path)
        meta = get_saved_mix_metadata(cache_path, tracks)
        seed = (meta.get("seed") or (tracks[0] if tracks else "")).strip()
        size = int(meta.get("size") or len(tracks) or get_playlist_size())
    except MusicIPError as exc:
        notify(str(exc), xbmcgui.NOTIFICATION_WARNING if "cancelled" in str(exc).lower() else xbmcgui.NOTIFICATION_ERROR)
        log_mixing(str(exc), xbmc.LOGERROR)
        end_directory(HANDLE, succeeded=False, updateListing=update_listing, cacheToDisc=False)
        return

    created = False
    if force_refresh:
        if not seed:
            notify("Stored mix does not contain a valid seed song.", xbmcgui.NOTIFICATION_ERROR)
            end_directory(HANDLE, succeeded=False, updateListing=update_listing, cacheToDisc=False)
            return
        try:
            tracks = fetch_mix_confirmed(seed, size)
            cache_path = create_current_mix(seed, size, tracks, refresh_token=refresh_token)
            queue_mix_assist_for_new_mix(cache_path, tracks)
            meta = get_saved_mix_metadata(cache_path, tracks)
            created = True
        except MusicIPError as exc:
            notify(str(exc), xbmcgui.NOTIFICATION_WARNING if "cancelled" in str(exc).lower() else xbmcgui.NOTIFICATION_ERROR)
            log_mixing(str(exc), xbmc.LOGERROR)
            end_directory(HANDLE, succeeded=False, updateListing=update_listing, cacheToDisc=False)
            return

    kind = "Saved" if is_mix_saved(meta) else "Current"
    xbmcplugin.setPluginCategory(HANDLE, f"{kind} mix: {path_to_label(seed)}")
    xbmcplugin.setContent(HANDLE, "songs")
    xbmcplugin.addSortMethod(HANDLE, xbmcplugin.SORT_METHOD_UNSORTED)
    list_mix_tracks(cache_path, tracks, seed, size, update_listing, "browse_saved_mix")
    if created and tracks:
        play_new_mix_if_idle(tracks)
    apply_pending_focus(focus_index, focus_token)

# --- Mix history -------------------------------------------------------------------------------
# What happened to a saved mix, oldest first, in the sidecar's "history" list. Shown in the mix information.

MIX_HISTORY_KEY = "history"
MIX_HISTORY_LIMIT = 200


def mix_track_labels(cache_path: str, paths: list[str]) -> list[str]:
    """"Artist - Title" from the mix's recorded metadata, else from the file name."""
    meta = load_json_file(mix_meta_path_from_cache_path(cache_path))
    snapshots = meta.get("track_metadata_by_path") if isinstance(meta, dict) else None
    snapshots = snapshots if isinstance(snapshots, dict) else {}
    labels = []
    for path in paths:
        snapshot = snapshots.get(canonical_audio_path(path))
        title = str(snapshot.get("title") or "").strip() if isinstance(snapshot, dict) else ""
        artist = snapshot.get("artist") if isinstance(snapshot, dict) else ""
        artist = ", ".join(artist) if isinstance(artist, list) else str(artist or "").strip()
        labels.append(f"{artist} - {title}" if title and artist else title or path_to_label(path))
    return labels


def record_mix_history(cache_path: str, kind: str, **details) -> None:
    """Add an event to the mix's history. Never fails the action it records."""
    try:
        meta_path = mix_meta_path_from_cache_path(cache_path)
        meta = load_json_file(meta_path)
        meta = meta if isinstance(meta, dict) else {}
        history = [event for event in meta.get(MIX_HISTORY_KEY) or [] if isinstance(event, dict)]
        history.append(dict(details, kind=kind, ts=int(time.time())))
        meta[MIX_HISTORY_KEY] = history[-MIX_HISTORY_LIMIT:]
        save_json_file(meta_path, meta)
        log_mixing(f"Mix history of {os.path.basename(cache_path)!r}: {kind} {json.dumps(details, ensure_ascii=False, default=str)}")
    except Exception as exc:
        log_mixing(f"Mix history: could not record {kind!r} for {cache_path!r}: {exc}", xbmc.LOGWARNING)
    if kind in ("ai_tidy_up", "ai_undone", "intent_edited", "more_like_this"):
        mix_assist_usage.emit("mix", event=kind, automatic=bool(details.get("automatic")),
                              judged=int(details.get("judged") or 0),
                              **{key: len(details.get(key) or []) for key in ("replaced", "removed", "added", "skipped")})


def describe_mix_parameters(params: dict) -> str:
    """The parameters a mix was made with, MusicIP's own too in a mix it made."""
    if not isinstance(params, dict) or not params:
        return ""
    reject = int(params.get("rejectsize") or 0)
    parts = [f"variety {params.get('variety', '?')}"]
    if made_by_musicip(params):
        parts.append(f"style {params.get('style_ui', '?')}/10")
    parts.append(f"no artist repeat within {reject} tracks" if reject > 0 else "artists may repeat")
    if made_by_musicip(params):
        parts.append(f"filter {params.get('filter')}" if params.get("filter") else "no filter")
    return ", ".join(parts)


def history_list(prefix: str, labels: list[str]) -> list[str]:
    return [f"{prefix} {label}" for label in labels]


def format_history_created(event: dict) -> list[str]:
    verb = "Created again" if event.get("again") else "Created"
    line = f"{verb} from {event.get('seed', '?')}: {event.get('tracks', '?')} tracks"
    return [line + (f" ({event['parameters']})" if event.get("parameters") else "")]


def format_history_saved(event: dict) -> list[str]:
    return [f"Saved as \"{event.get('name', '')}\""]


def format_history_removed(event: dict) -> list[str]:
    return [f"You removed {event.get('track', '?')}"]


def format_history_more_like_this(event: dict) -> list[str]:
    added = event.get("added") or []
    lines = [f"\"More like this\" for {event.get('song', '?')} added {len(added)} track(s):"] + history_list("+", added)
    skipped = event.get("skipped") or []
    if skipped:
        lines.append(f"The checks skipped {len(skipped)} that didn't fit:")
        lines += [f"x {entry.get('track', '?')} ({entry.get('reason', '')})" for entry in skipped]
    return lines


def format_history_less_like_this(event: dict) -> list[str]:
    removed = event.get("removed") or []
    return [f"\"Less like this\" for {event.get('song', '?')} removed {len(removed)} track(s):"] + \
        history_list("-", removed)


def format_history_repaired(event: dict) -> list[str]:
    replaced = event.get("replaced") or []
    how = "Repaired automatically" if event.get("automatic") else "Repaired"
    return [f"{how}: {len(replaced)} missing file(s) replaced:"] + \
        [f"{entry.get('old', '?')} {ARROW} {entry.get('new', '?')}" for entry in replaced]


def format_history_ai_tidy_up(event: dict) -> list[str]:
    who = "The new mix was checked" if event.get("automatic") else "The mix was tidied up"
    replaced, removed = event.get("replaced") or [], event.get("removed") or []
    if not replaced and not removed:
        return [f"{who}: every track fits"]
    lines = [f"{who}: {len(replaced)} replaced, {len(removed)} removed"]
    lines += [f"{entry.get('old', '?')} {ARROW} {entry.get('new', '?')} ({entry.get('reason', '')})" for entry in replaced]
    lines += [f"- {entry.get('track', '?')} ({entry.get('reason', '')})" for entry in removed]
    return lines


def format_history_ai_undone(event: dict) -> list[str]:
    return ["You undid the changes of the checks"]


def format_history_intent_edited(event: dict) -> list[str]:
    text = event.get("text") or ""
    return [f"You described the mix: \"{text}\""] if text else ["You removed your description; the AI's is used again"]


def format_history_assist_settings(event: dict) -> list[str]:
    parts = [f"Character {event['openness']}"] if event.get("openness") else []
    if event.get("perspective"):
        parts.append(f"Intent {event['perspective']}")
    if event.get("intent"):
        parts.append(f"about \"{event['intent']}\"")
    who = "When you created the mix, you set the checks to" if event.get("at_creation") else "You set the checks to"
    return [f"{who} {'; '.join(parts)}"]


MIX_HISTORY_FORMATTERS = {
    "assist_settings": format_history_assist_settings,
    "ai_tidy_up": format_history_ai_tidy_up,
    "ai_undone": format_history_ai_undone,
    "intent_edited": format_history_intent_edited,
    "named": lambda event: [f"The AI named the mix \"{event.get('name', '')}\""],
    "renamed": lambda event: [f"You named the mix \"{event['name']}\"" if event.get("name")
                              else "You removed your name; the AI's is used again"],
    "created": format_history_created,
    "saved": format_history_saved,
    "removed": format_history_removed,
    "more_like_this": format_history_more_like_this,
    "less_like_this": format_history_less_like_this,
    "repaired": format_history_repaired,
    "restored": lambda event: ["Restored from the recent mixes (its files were gone); not saved"],
    "resumed": lambda event: [
        f"Resumed from the recent mixes: {event.get('song', '?')}"
        + (f" at {format_song_time(event['seconds'])}" if event.get("seconds") else ""),
        f"It had stopped {format_sidecar_ts(event.get('left_ts'))} ({mix_end_text(event.get('left_why'))})"],
}


def mix_history_events(meta: dict) -> list[dict]:
    """The history's events, oldest first; the AI's naming only once the mix is saved (see mix_name)."""
    return [event for event in meta.get(MIX_HISTORY_KEY) or []
            if isinstance(event, dict) and (event.get("kind") != "named" or is_mix_saved(meta))]


def build_mix_history_text(meta: dict) -> str:
    """The history, newest first."""
    events = mix_history_events(meta)
    if not events:
        return "Nothing recorded yet. The history starts with mixes created or changed from now on."
    blocks = []
    for event in reversed(events):
        formatter = MIX_HISTORY_FORMATTERS.get(str(event.get("kind") or ""))
        lines = formatter(event) if formatter else [str(event.get("kind") or "?")]
        blocks.append("\n".join([f"{format_sidecar_ts(event.get('ts'))}  {lines[0]}"] + [f"    {line}" for line in lines[1:]]))
    return "\n\n".join(blocks)


def format_sidecar_ts(value: object) -> str:
    try:
        ts = int(value or 0)
    except Exception:
        ts = 0

    if ts <= 0:
        return "unknown"

    try:
        return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts))
    except Exception:
        return str(ts)


def build_mix_info_message(cache_path: str) -> str:
    tracks = load_mix_by_cache_path(cache_path)
    meta = get_saved_mix_metadata(cache_path, tracks)

    params = meta.get("mix_generation_parameters")
    if not isinstance(params, dict):
        params = {}

    consistency = meta.get("consistency")
    if not isinstance(consistency, dict):
        consistency = {}

    readiness = meta.get("repair_readiness")
    if not isinstance(readiness, dict):
        readiness = {}

    lines = [
        *([f"Name: {mix_name(meta)} ({format_calendar_date(int(meta.get('updated_ts') or 0))})"] if mix_name(meta) else []),
        f"Label: {meta.get('label') or path_to_label(meta.get('seed') or cache_path)}",
        f"Seed: {meta.get('seed') or 'unknown'}",
        f"Tracks: {meta.get('track_count') or len(tracks)}",
        f"Created: {format_sidecar_ts(meta.get('updated_ts'))}",
        f"Saved: {format_sidecar_ts(meta.get('saved_ts') or meta.get('updated_ts')) if is_mix_saved(meta) else 'not yet'}",
        f"Modified: {format_sidecar_ts(meta.get('modified_ts'))}",
        "",
        "Mix generation parameters:",
    ]

    if params:
        reject_size = int(params.get("rejectsize") or 0)
        reject_text = (
            f"do not repeat artist within {reject_size} tracks"
            if reject_size > 0
            else "disabled"
        )
        musicip = made_by_musicip(params)
        lines.extend([f"Made by: {'MusicIP' if musicip else 'the sound engine'}",
                      f"Size: {params.get('size', 'unknown')} tracks"]
                     + ([f"Style: {params.get('style_ui', 'unknown')}/10 - {params.get('style_label', '')} "
                         f"(API {params.get('style', 'unknown')})"] if musicip else [])
                     + [f"Variety: {params.get('variety', 'unknown')}"]
                     + ([f"Filter: {params.get('filter') or '<none>'}"] if musicip else [])
                     + [f"Artist repeat: {reject_text}",
                        f"Recorded: {format_sidecar_ts(meta.get('mix_generation_parameters_ts'))}"])
    else:
        lines.append("No generation parameters recorded for this mix.")

    lines.extend([
        "",
        "Consistency:",
        f"Status: {consistency.get('status') or 'unknown'}",
        f"Missing files: {consistency.get('missing_files', 0)}",
        f"Checked: {format_sidecar_ts(consistency.get('checked_ts'))}",
    ])

    if readiness:
        lines.extend([
            "",
            "Repair readiness:",
            f"Status: {readiness.get('status') or 'unknown'}",
            f"Reason: {readiness.get('reason') or ''}",
            f"Missing files still listed by Kodi: {len(readiness.get('still_listed') or [])}",
            f"Checked: {format_sidecar_ts(readiness.get('checked_ts'))}",
        ])

    return "\n".join(lines)


def show_mix_info(cache_path: str) -> None:
    """The mix information in the information window (tabs, charts); the text viewer when Kodi can't show it."""
    try:
        info = mix_info_parts(cache_path)
    except Exception as exc:
        xbmcgui.Dialog().ok("Mix information", f"Could not read mix information.\n\n{exc}")
        return
    show_info_window(info["title"], info["facts"], mix_info_tabs(info),
                     lambda: show_text_page("Mix information", mix_info_page_text(info)))


def show_text_page(heading: str, text: str) -> None:
    try:
        xbmcgui.Dialog().textviewer(plain(heading), plain(text))
    except Exception:
        xbmcgui.Dialog().ok(plain(heading), plain(text))


# --- The information window: a heading, a line of facts, tabs down the left, some with a chart ----------------
# resources/skins/Default/1080i/script-musicip-info.xml; the window shows what its properties say. Kodi shows
# [B]...[/B] as bold headings.

INFO_WINDOW_XML = "script-musicip-info.xml"
INFO_TAB_IDS = tuple(range(201, 207))  # up to six tabs
INFO_TEXT_GROUP = 300  # the scrollbars of the text
INFO_CHART_SIZE = (1150, 470)  # a tab's chart in pixels (the window is laid out for 1920 x 1080)
CHART_FONT = "special://xbmc/media/Fonts/arial.ttf"  # DejaVu Sans; Estuary's Noto Sans draws badly in Pillow


class InfoWindow(xbmcgui.WindowXMLDialog):
    """Moving onto a tab shows it. A tab is a dict: title, text and, optionally, image (a chart)."""

    def setup(self, heading: str, facts: str, tabs: list[dict]) -> "InfoWindow":
        self.heading, self.facts, self.tabs = heading, facts, tabs[:len(INFO_TAB_IDS)]
        return self

    def onInit(self) -> None:
        self.setProperty("heading", plain(self.heading))
        self.setProperty("facts", plain(self.facts))
        for number, tab in enumerate(self.tabs, start=1):
            self.setProperty(f"tab{number}", plain(tab["title"]))
        self.show_tab(0)
        self.setFocusId(INFO_TAB_IDS[0])

    def show_tab(self, index: int) -> None:
        tab = self.tabs[index]
        self.setProperty("tab", str(index + 1))
        self.setProperty("image", tab.get("image") or "")
        self.setProperty("text", plain(tab.get("text") or ""))

    def onFocus(self, control_id: int) -> None:
        if control_id in INFO_TAB_IDS[:len(self.tabs)]:
            try:
                self.show_tab(INFO_TAB_IDS.index(control_id))
            except RuntimeError:  # Kodi tells of a focus change while the window closes: it is gone
                pass

    def onClick(self, control_id: int) -> None:
        if control_id in INFO_TAB_IDS:
            try:
                self.setFocusId(INFO_TEXT_GROUP)
            except RuntimeError:
                pass


# --- Claude statistics: what it costs and what it does (Settings: "Show statistics") ----------------------
# mixassist.usage counts; the events are kept in usage.db for a year. The AI calls are told apart by their system
# prompt: rating new music, describing a mix (its intent, its name), judging tracks against an intent.

AI_FAILURE_LABELS = {mix_assist_claude.USAGE_LIMIT: "usage limit", mix_assist_claude.NOT_LOGGED_IN: "not logged in",
                     mix_assist_claude.TIMEOUT: "no answer in time", mix_assist_claude.NOT_FOUND: "CLI not found",
                     mix_assist_claude.FAILED: "failed"}
RADIO_UNCHECKED_REASONS = {"the AI check took too long": "slow", "the AI check failed": "failed",
                           "nothing fitted and the station was about to run dry": "dry"}


def usage_log() -> mix_assist_usage.UsageLog:
    return mix_assist_usage.UsageLog(os.path.join(get_profile_dir(), "mixassist", "usage.db"))


def ai_purpose(system_prompt: str) -> str:
    check = mix_assist_checks.perspective_of(system_prompt)  # describing or judging, from any perspective
    if check:
        return check[0]
    return "rating" if system_prompt == mix_assist_dimensions.build_system_prompt() else "other"


def record_usage(kind: str, **fields) -> None:
    if kind == "ai_call":
        fields["purpose"] = ai_purpose(str(fields.pop("system_prompt", "")))
    usage_log().record(kind, **fields)


mix_assist_usage.set_sink(record_usage)
# AI Mix Assist's steps go to kodi.log while its logging is on (Settings > Logging).
mix_assist_trace.set_sink(log_ai, lambda: logs.enabled("ai"))


def format_count(value: float) -> str:
    return f"{int(round(value)):,}"


def format_tokens(value: float) -> str:
    if value >= 1_000_000:
        return f"{value / 1_000_000:.2f} M"
    return f"{value / 1000:.0f} k" if value >= 1000 else str(int(value))


def format_share(part: float, whole: float) -> str:
    return f"{round(100 * part / whole)} %" if whole else "-"


def ai_statistics_lines(total: dict) -> list[str]:
    requests = total.get("requests", 0)
    if not requests:
        return ["No requests."]
    purposes = ", ".join(f"{format_count(total[f'requests_{purpose}'])} {purpose}"
                         for purpose in mix_assist_usage.PURPOSES if total.get(f"requests_{purpose}"))
    lines = [f"{format_count(requests)} requests" + (f": {purposes}" if purposes else "")]
    if total.get("failed"):
        kinds = ", ".join(f"{label} {format_count(total[f'failed_{kind}'])}" for kind, label in AI_FAILURE_LABELS.items()
                          if total.get(f"failed_{kind}"))
        lines.append(f"{format_count(total['failed'])} failed ({kinds})")
    read = total.get("cache_read_tokens", 0)
    sent = total.get("input_tokens", 0) + read + total.get("cache_write_tokens", 0)
    lines.append(f"Tokens: {format_tokens(sent)} in ({format_tokens(read)} of them from Claude's prompt cache), "
                 f"{format_tokens(total.get('output_tokens', 0))} out")
    if total.get("cost_usd"):
        lines.append(f"Equivalent API cost: ${total['cost_usd']:.2f} (not billed: the subscription covers it)")
    if total.get("seconds_average") is not None:
        lines.append(f"Time: {total['seconds_average']:.1f} s on average, {total['seconds_longest']:.0f} s the longest")
    timed = total.get("timed_requests", 0)
    if timed:
        lines.append(f"Waiting for Claude's servers: {total.get('api_seconds', 0) / timed:.1f} s on average; "
                     f"{total.get('turns', 0) / timed:.2f} turns per request")
    return lines


def cache_statistics_lines(total: dict) -> list[str]:
    hits, misses = total.get("cache_hits", 0), total.get("cache_misses", 0)
    reused, asked = total.get("verdict_hits", 0), total.get("verdict_misses", 0)
    lines = []
    if hits + misses:
        lines += [f"Albums looked up: {format_count(hits + misses)}, already rated: {format_count(hits)} "
                  f"({format_share(hits, hits + misses)})",
                  f"Newly rated: {format_count(total.get('rated', 0))}"]
    if reused + asked:
        lines.append(f"Tracks judged against a known intent: {format_count(reused + asked)}, verdict kept from before: "
                     f"{format_count(reused)} ({format_share(reused, reused + asked)})")
    return lines or ["No lookups."]


def mix_statistics_lines(total: dict) -> list[str]:
    lines = []
    if total.get("tidy_ups"):
        lines.append(f"Checks: {format_count(total['tidy_ups'])} ({format_count(total.get('tidy_ups_automatic', 0))} "
                     f"of new mixes, {format_count(total.get('tidy_ups_requested', 0))} on request), "
                     f"{format_count(total.get('judged', 0))} tracks judged")
        lines.append(f"Replaced: {format_count(total.get('replaced', 0))}, removed: {format_count(total.get('removed', 0))}")
    if total.get("tidy_ups_changed") or total.get("undone"):
        lines.append(f"Undone by you: {format_count(total.get('undone', 0))} of {format_count(total.get('tidy_ups_changed', 0))} "
                     f"tidy-ups that changed a mix ({format_share(total.get('undone', 0), total.get('tidy_ups_changed', 0))})")
    if total.get("intent_edited"):
        lines.append(f"\"What it is about\" rewritten by you: {format_count(total['intent_edited'])}")
    if total.get("more_like_this"):
        lines.append(f"More like this: {format_count(total['more_like_this'])} times, "
                     f"{format_count(total.get('more_added', 0))} tracks added, "
                     f"{format_count(total.get('more_skipped', 0))} skipped as not close enough")
    return lines or ["Nothing checked."]


def radio_statistics_lines(total: dict) -> list[str]:
    lines = []
    if total.get("radio_starts"):
        lines.append(f"Stations checked at the start: {format_count(total['radio_starts'])} "
                     f"({format_count(total.get('radio_start_removed', 0))} songs taken out)")
    if total.get("radio_refills"):
        kept, skipped = total.get("radio_kept", 0), total.get("radio_skipped", 0)
        lines.append(f"Refills checked: {format_count(total['radio_refills'])}; songs kept {format_count(kept)}, "
                     f"skipped {format_count(skipped)} ({format_share(kept, kept + skipped)} kept)")
    if total.get("radio_unchecked"):
        reasons = ", ".join(f"{label} {format_count(total[f'radio_unchecked_{key}'])}"
                            for key, label in (("slow", "AI too slow"), ("failed", "AI failed"),
                                               ("dry", "about to run dry"), ("other", "other"))
                            if total.get(f"radio_unchecked_{key}"))
        lines.append(f"Refills added unchecked: {format_count(total['radio_unchecked'])} ({reasons})")
    if total.get("radio_nothing_fitted"):
        lines.append(f"Refills where nothing fitted: {format_count(total['radio_nothing_fitted'])}")
    if total.get("radio_musicip_failed"):
        lines.append(f"Source outages: {format_count(total['radio_musicip_failed'])}")
    return lines or ["No stations checked."]


def statistics_periods(events: list, now: float) -> list[tuple[str, list]]:
    midnight = time.mktime(time.localtime(now)[:3] + (0, 0, 0, 0, 0, -1))
    return [("Today", [event for event in events if event[0] >= midnight]),
            ("Last 7 days", [event for event in events if event[0] >= now - 7 * 86400]),
            ("Last 30 days", [event for event in events if event[0] >= now - 30 * 86400]),
            ("All time", events)]


def statistics_tabs(events: list, now: float, charts: bool = True) -> list[dict]:
    """AI | Rating cache | Mix Assist | Radio: each with today, the last 7 and 30 days and all time."""
    periods = [(title, mix_assist_usage.summarise(chunk)) for title, chunk in statistics_periods(events, now)]

    def text(lines_of, extra: list[str] = ()) -> str:
        blocks = ["\n".join([info_heading(title)] + lines_of(total)) for title, total in periods]
        return "\n\n".join(blocks + list(extra))

    stored = []
    try:
        store = mix_assist_store()
        stored = [f"Ratings stored: {format_count(store.count())} albums (by {ai_model('rating')})",
                  f"Verdicts stored: {format_count(store.verdicts.count())}"]
        store.close()
    except Exception:
        pass
    ai = {"title": "AI requests", "text": text(ai_statistics_lines)}
    if charts and any(event[1] == "ai_call" for event in events):
        ai["image"] = chart_path("statistics")
        render_statistics_chart(events, now, ai["image"], chart_font_path())
    return [ai, {"title": "Rating cache", "text": text(cache_statistics_lines, stored)},
            {"title": "Mix Assist", "text": text(mix_statistics_lines)},
            {"title": "Radio", "text": text(radio_statistics_lines)}]


STATISTICS_DAYS = 30
STATISTICS_COLORS = {"rating": "#4C9BE8", "describing": "#F2C14E", "judging": "#E45756", "tokens": "#FFFFFF"}


def render_statistics_chart(events: list, now: float, path: str, font: str) -> str:
    """The AI requests per day of the last 30 days, by purpose (left), and the tokens (thousands, right)."""
    keys = [f"requests_{purpose}" for purpose in mix_assist_usage.PURPOSES] + \
        ["input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens"]
    days = mix_assist_usage.daily(events, STATISTICS_DAYS, now, keys)
    tokens = [sum(day[key] for key in keys[3:]) / 1000 for day in days]
    series = [{"name": purpose.capitalize(), "color": STATISTICS_COLORS[purpose], "axis": "left",
               "values": [day[f"requests_{purpose}"] for day in days]} for purpose in mix_assist_usage.PURPOSES]
    series.append({"name": "Tokens, k", "color": STATISTICS_COLORS["tokens"], "axis": "right", "values": tokens})
    left = (0, nice_ceiling(max([value for item in series[:-1] for value in item["values"]] + [10])))
    right = (0, nice_ceiling(max(tokens + [10])))
    data = {"series": series, "years": right}
    legends = [f"{format_count(sum(item['values']))} in {STATISTICS_DAYS} days" for item in series[:-1]] + \
        [f"{format_count(sum(tokens))} k in {STATISTICS_DAYS} days"]
    first = time.strftime("%d %b", time.localtime(now - (STATISTICS_DAYS - 1) * 86400))
    texts = line_chart_texts(data, first, "Today", legends, left_range=left)
    chart_series = [mix_assist_chart.Series(item["name"], mix_assist_chart.hex_color(item["color"]), item["values"],
                                            item["axis"]) for item in series]
    return mix_assist_chart.render_chart(path, list(range(STATISTICS_DAYS)), chart_series, INFO_CHART_SIZE, DRIFT_PLOT,
                                         left, right, texts=texts, font_path=font, opacity=CHART_LINE_OPACITY)


def nice_ceiling(value: float) -> int:
    """The next of 10, 20, 50, 100, 200, 500, ... at or above value: round numbers on a chart's axis."""
    step = 10
    while True:
        for factor in (1, 2, 5):
            if value <= step * factor:
                return step * factor
        step *= 10


def show_mix_assist_statistics() -> None:
    events = usage_log().events()
    if not events:
        xbmcgui.Dialog().ok("Claude statistics", "Nothing counted yet. The checks count their requests and "
                                                         "results from now on.")
        return
    now = time.time()
    requests = sum(1 for event in events if event[1] == "ai_call")
    facts = f"Counted since {format_calendar_date(events[0][0])} | {format_count(requests)} AI requests"
    show_info_window("Claude statistics", facts, statistics_tabs(events, now),
                     lambda: show_text_page("Claude statistics", "\n\n".join(
                         f"{info_heading(tab['title'].upper())}\n\n{tab['text']}"
                         for tab in statistics_tabs(events, now, charts=False))))


def reset_mix_assist_statistics() -> None:
    if xbmcgui.Dialog().yesno("Claude statistics", "Delete all statistics counted so far?"):
        usage_log().clear()
        notify("Statistics deleted.")


# --- The sound engine's set-up and analysis (Settings > Advanced) -------------------------------------------------
SOUND_ENGINE_HEADING = "Sound engine"


def show_soundprint_status() -> None:
    show_text_page(SOUND_ENGINE_HEADING, "\n\n".join(soundprint.status_lines(soundprint_data())))


def start_soundprint_analysis(reason: str = "asked for in the settings", quiet: bool = False) -> bool:
    """Start analysing the library's new and changed songs in the background; True if one started."""
    data = soundprint_data()
    try:
        started = soundprint.start_analysis(data, kodi_userdata(), kodi_pid=os.getpid())  # Kodi's process
    except soundprint.SoundprintError as exc:
        log_general(f"Sound engine analysis ({reason}) not started: {exc}", xbmc.LOGWARNING, always=True)
        if not quiet:
            xbmcgui.Dialog().ok(SOUND_ENGINE_HEADING, plain(f"{exc}\n\nSettings > Advanced > Set up the sound engine."))
        return False
    if not started["started"]:
        log_general(f"Sound engine analysis ({reason}): one is running already (process {started['pid']}).",
                    always=True)
        if not quiet:
            notify("The sound engine is analysing already.")
        return False
    log_general(f"Sound engine analysis started ({reason}): process {started['pid']}, command "
                f"{started['command']!r}, data {data!r}; each song is logged in {os.path.join(data, 'analysis.log')!r}.",
                always=True)
    if not quiet:
        notify("The sound engine analyses new songs in the background.")
    return True


def stop_soundprint_analysis() -> None:
    if soundprint.stop_analysis(soundprint_data()):
        log_general("Sound engine analysis: asked to stop (it goes on where it stopped next time).", always=True)
        notify("The analysis stops after the songs in hand.")
    else:
        notify("No analysis is running.")


def set_up_soundprint() -> None:
    """Make the sound engine's own Python environment and download its model, with a Python the listener has."""
    pythons = soundprint.base_pythons(get_setting("soundprint_base_python", "").strip())
    if not pythons:
        xbmcgui.Dialog().ok(SOUND_ENGINE_HEADING, "No Python was found. Install Python 3.9 or later (python.org), or "
                                                  "enter where it is in Settings > Advanced > Python for the set-up.")
        return
    if not xbmcgui.Dialog().yesno(SOUND_ENGINE_HEADING, plain(
            f"Set up the sound engine with {pythons[0]}?\n\nIt makes its own Python environment in the add-on's data "
            f"folder (about 200 MB: numpy, onnxruntime, PyAV) and downloads the DCLAP sound model (22 MB, licence "
            f"AGPL-3.0, not part of the add-on). This takes a few minutes.")):
        return
    data = soundprint_data()
    log_general(f"Sound engine set-up with {pythons[0]!r} in {data!r}.", always=True)
    with BackgroundProgress("Setting up the sound engine") as progress:
        progress(10, "Installing numpy, onnxruntime and PyAV, then the model")
        try:
            said = soundprint.setup(data, kodi_userdata(), pythons[0])
        except soundprint.SoundprintError as exc:
            log_general(f"Sound engine set-up failed: {exc} (the whole output is in "
                        f"{os.path.join(data, 'setup.log')!r})", xbmc.LOGERROR, always=True)
            xbmcgui.Dialog().ok(SOUND_ENGINE_HEADING, plain(f"{exc}\n\nDetails: {os.path.join(data, 'setup.log')}"))
            return
    log_general(f"Sound engine set up: {said}", always=True)
    if xbmcgui.Dialog().yesno(SOUND_ENGINE_HEADING, "The sound engine is set up. Analyse the library now? It runs in "
                                                    "the background at low priority (about 0.4 s per song on a "
                                                    "4-core PC) and goes on where it stopped when stopped."):
        start_soundprint_analysis("after the set-up")


def show_info_window(heading: str, facts: str, tabs: list[dict], fallback) -> None:
    try:
        set_highlight_properties()
        window = InfoWindow(INFO_WINDOW_XML, ADDON.getAddonInfo("path"), "Default", "1080i").setup(heading, facts, tabs)
    except Exception as exc:
        log_general(f"The information window is not available ({exc}); showing the text instead", xbmc.LOGWARNING)
        fallback()
        return
    window.doModal()
    del window


# --- The skin's highlight colour, so the information window blends in -----------------------------------------
# Skins keep it in different places: jurialmunkey's skins (Arctic Fuse, Arctic Horizon, Arctic Zephyr) in a skin
# string the listener picks, Estuary and many others as a named colour in their colour file (the colour theme's
# colors/<theme>.xml over colors/defaults.xml). The window reads it from the Home window's properties.

SKIN_HIGHLIGHT_STRINGS = ("focuscolor.name",)
SKIN_HIGHLIGHT_COLOR_NAMES = ("button_focus", "highlight", "focus", "accent")
DEFAULT_HIGHLIGHT = "FF2E6FD8"
HIGHLIGHT_TEXT_DARK, HIGHLIGHT_TEXT_LIGHT = "FF272727", "FFFFFFFF"
HIGHLIGHT_PROPERTY = "MusicIP.Highlight"  # also .Dim (the shown tab when the focus is elsewhere) and .Text
HOME_WINDOW = 10000


def color_value(text: str, named: dict | None = None) -> str:
    """AARRGGBB for a colour as skins write it (RRGGBB, AARRGGBB, #..., or a name in the colour file); "" if none."""
    text = str(text or "").strip()
    if named and text in named:
        text = str(named[text]).strip()
    text = text.lstrip("#")
    if re.fullmatch(r"[0-9A-Fa-f]{6}", text):
        return "FF" + text.upper()
    return text.upper() if re.fullmatch(r"[0-9A-Fa-f]{8}", text) else ""


def skin_colors() -> dict:
    """The skin's named colours: its defaults, then the colour theme the listener picked."""
    folder = xbmcvfs.translatePath("special://skin/colors")
    theme = str(xbmc.getInfoLabel("Skin.CurrentColourTheme") or "").strip()
    files = ["defaults"] + ([theme] if theme and theme.lower() not in ("skindefault", "default", "defaults") else [])
    colors: dict = {}
    for name in files:
        try:
            tree = ElementTree.parse(os.path.join(folder, f"{name}.xml"))
        except (OSError, ElementTree.ParseError):
            continue
        colors.update({element.get("name"): (element.text or "").strip() for element in tree.iter("color")
                       if element.get("name")})
    return colors


def skin_highlight() -> tuple[str, str]:
    """The skin's highlight colour and the text colour on it (AARRGGBB); a blue with white text without one."""
    colors = skin_colors()
    for key in SKIN_HIGHLIGHT_STRINGS:
        color = color_value(xbmc.getInfoLabel(f"Skin.String({key})"), colors)
        if color:  # these skins write dark text on the highlight, unless the listener turned that round
            reverted = xbmc.getCondVisibility("Skin.HasSetting(RevertSelectedText)")
            return color, HIGHLIGHT_TEXT_LIGHT if reverted else HIGHLIGHT_TEXT_DARK
    color = next((color_value(colors[name], colors) for name in SKIN_HIGHLIGHT_COLOR_NAMES
                  if color_value(colors.get(name), colors)), "") or DEFAULT_HIGHLIGHT
    red, green, blue = (int(color[index:index + 2], 16) / 255 for index in (2, 4, 6))
    light = 0.2126 * red + 0.7152 * green + 0.0722 * blue > 0.6
    return color, HIGHLIGHT_TEXT_DARK if light else HIGHLIGHT_TEXT_LIGHT


def set_highlight_properties() -> None:
    color, text = skin_highlight()
    dim = f"{max(0x30, int(int(color[:2], 16) * 0.4)):02X}{color[2:]}"
    home = xbmcgui.Window(HOME_WINDOW)
    home.setProperty(HIGHLIGHT_PROPERTY, color)
    home.setProperty(f"{HIGHLIGHT_PROPERTY}.Dim", dim)
    home.setProperty(f"{HIGHLIGHT_PROPERTY}.Text", text)


def chart_path(kind: str) -> str:
    """A new file each time (Kodi caches images by path); older charts of this kind are removed."""
    folder = os.path.join(get_profile_dir(), "charts")
    os.makedirs(folder, exist_ok=True)
    for name in os.listdir(folder):
        if name.startswith(f"{kind}_") and name.endswith(".png"):
            try:
                os.remove(os.path.join(folder, name))
            except OSError:
                pass
    return os.path.join(folder, f"{kind}_{int(time.time() * 1000)}.png")


def chart_font_path() -> str:
    """The font for the text in charts, which ships with Kodi; "" without it (no text in charts)."""
    try:
        path = xbmcvfs.translatePath(CHART_FONT)
    except Exception:
        return ""
    return path if os.path.isfile(path) else ""


# --- The mix information ------------------------------------------------------------------------------------
# What the mix is, what it is about, how it sounds (a chart of its ratings), its course track by track, what AI
# Mix Assist changed, how it was made, its files, its history. The text page has it all, top to bottom.

def info_heading(text: str) -> str:
    return f"[B]{text}[/B]"


def format_play_length(seconds: int) -> str:
    minutes = max(0, int(seconds)) // 60
    return f"{minutes // 60} h {minutes % 60:02d} min" if minutes >= 60 else f"{minutes} min"


def mix_track_snapshots(meta: dict, tracks: list[str]) -> list[dict]:
    snapshots = meta.get("track_metadata_by_path") if isinstance(meta.get("track_metadata_by_path"), dict) else {}
    return [snapshots.get(canonical_audio_path(track)) or {} for track in tracks]


def mix_sound_profile(rows: list[dict], kept: set) -> dict | None:
    """The mix's average rating per dimension, with its range, from the ratings of the tracks it keeps (a check's
    rows); None when too few are rated. Worked out at each AI Mix Assist check and stored with the mix, so the
    information page shows it at once."""
    rated = [row["entry"] for row in rows if row.get("entry") and row["position"] in kept]
    if len(rated) < max(3, len(kept) // 2):
        return None
    values = {}
    for key in mix_assist_dimensions.ALL_KEYS:
        numbers = [float(entry[key]) for entry in rated if isinstance(entry.get(key), (int, float))]
        if numbers:
            values[key] = [sum(numbers) / len(numbers), min(numbers), max(numbers)]
    return {"rated": len(rated), "tracks": len(kept), "ts": int(time.time()), "values": values}


def mix_course(plan: dict) -> list[list]:
    """Each track's ratings in the mix's order after the check (ALL_KEYS order; None where not rated)."""
    rows = {row["position"]: row for row in plan["rows"]}
    changes = {change["position"]: change for change in plan["changes"]}
    course = []
    for position in sorted(rows):
        if position in plan["removed"]:
            continue
        entry = (changes[position].get("entry") if position in changes else rows[position].get("entry")) or {}
        course.append([round(float(entry[key]), 1) if isinstance(entry.get(key), (int, float)) else None
                       for key in mix_assist_dimensions.ALL_KEYS])
    return course


def mix_tracks_key(tracks: list[str]) -> str:
    """Tells whether the mix's tracks changed since its ratings were stored."""
    return hashlib.sha1("\n".join(canonical_audio_path(track) for track in tracks).encode("utf-8")).hexdigest()[:16]


def dimension_name(key: str) -> str:
    if key == mix_assist_dimensions.ERA_KEY:
        return "Sounding year"
    return next(d.name for d in mix_assist_dimensions.DIMENSIONS if d.key == key)


def dimension_range_text(key: str, low: float, high: float) -> str:
    return f"{int(round(low))}-{int(round(high))}" if key == mix_assist_dimensions.ERA_KEY else f"{low:.0f}-{high:.0f}"


def mix_info_parts(cache_path: str) -> dict:
    """The parts of the mix information, for the window's tabs and for the text page."""
    tracks = load_mix_by_cache_path(cache_path)
    meta = get_saved_mix_metadata(cache_path, tracks)
    section = get_mix_assist_section(meta)
    snapshots = mix_track_snapshots(meta, tracks)
    info: dict = {"title": mix_name(meta) or meta.get("label") or path_to_label(meta.get("seed") or cache_path),
                  "checked": bool(section.get("checked_ts"))}

    # What the mix is
    durations = [int(snapshot.get("duration") or 0) for snapshot in snapshots]
    length = format_play_length(sum(durations))
    if durations and not all(durations):
        length = "about " + length
    info["facts"] = f"Created {format_sidecar_ts(meta.get('updated_ts'))} | {len(tracks)} tracks | {length}" + \
        ("" if is_mix_saved(meta) else " | not saved yet")
    seed = str(meta.get("seed") or (tracks[0] if tracks else ""))
    info["from"] = ""
    if seed:
        seed_snapshot = mix_track_snapshots(meta, [seed])[0]
        details = ", ".join(str(part) for part in (seed_snapshot.get("album"), seed_snapshot.get("year")) if part)
        info["from"] = f"From: {mix_track_labels(cache_path, [seed])[0]}" + (f" ({details})" if details else "")

    # What it is about
    about: list[str] = []
    intent = section.get("listener_intent") or section.get("intent")
    if intent or section.get("checked_ts") or "openness" in section or "character" in section:
        if intent:
            about.append(str(intent))
            stated = str(section.get("intent_perspective") or mix_assist_checks.DEFAULT_PERSPECTIVE)
            about.append("(in your words)" if section.get("listener_intent") else
                         "(as the AI put it)" if stated == mix_assist_checks.DEFAULT_PERSPECTIVE else
                         f"(as the AI put it, from the {stated} perspective)")
        index, perspective = mix_openness_index(meta), mix_perspective_index(meta)
        own = "character" in section or "openness" in section
        state = ("off for this mix" if mix_checks_off(meta) else
                 f"Character {mix_openness_label(index)}" + (" (chosen for this mix)" if own else "")
                 + f", Intent {perspective_label(perspective)}" + (" (chosen for this mix)" if "perspective" in section else ""))
        checked = f", last checked {format_sidecar_ts(section.get('checked_ts'))}" if section.get("checked_ts") else ""
        about.append(f"Checks: {state}{checked}")
    info["about"] = about

    # How it sounds: the ratings at the last check, then what the library says
    profile = section.get("profile") if isinstance(section.get("profile"), dict) else None
    info["profile"] = profile if profile and profile.get("values") else None
    info["values"], info["rated"] = [], ""
    if info["profile"]:
        for key, (average, low, high) in profile["values"].items():
            info["values"].append(f"{dimension_name(key)}: {dimension_value_text(key, average)} "
                                  f"(range {dimension_range_text(key, low, high)})")
        changed = profile.get("tracks_key") and profile["tracks_key"] != mix_tracks_key(tracks)
        info["rated"] = (f"(ratings of {profile['rated']} tracks, at the check on {format_sidecar_ts(profile.get('ts'))}"
                         + ("; the mix has changed since" if changed else "") + ")")
    sound: list[str] = []
    years = sorted(int(snapshot["year"]) for snapshot in snapshots if int(snapshot.get("year") or 0) > 0)
    if years:
        sound.append(f"Released {years[0]}-{years[-1]}, the middle half {years[len(years) // 4]}-{years[(3 * len(years)) // 4]}")
    artists = [str(snapshot.get("artist") or "") for snapshot in snapshots if snapshot.get("artist")]
    if artists:
        counts: dict[str, int] = {}
        for artist in artists:
            counts[artist] = counts.get(artist, 0) + 1
        repeated = [f"{artist} ({count})" for artist, count in sorted(counts.items(), key=lambda item: -item[1]) if count > 1][:5]
        sound.append(f"{len(counts)} artists" + (f"; more than once: {', '.join(repeated)}" if repeated else ""))
    genres: dict[str, int] = {}
    for snapshot in snapshots:
        for genre in snapshot.get("genre") or []:
            genres[str(genre)] = genres.get(str(genre), 0) + 1
    if genres:
        sound.append("Genres: " + ", ".join(f"{genre} ({count})" for genre, count in
                                             sorted(genres.items(), key=lambda item: -item[1])[:5]))
    info["sound"] = sound

    # What AI Mix Assist changed last
    changes: list[str] = []
    replaced, removed = section.get("replaced") or [], section.get("removed") or []
    changes += [f"{change.get('old_label', '')} {ARROW} {change.get('new_label', '')} ({change.get('reason', '')})"
                for change in replaced]
    changes += [f"Removed: {label}" for label in removed]
    if changes and section.get("previous_tracks"):
        changes.append("(\"Checks...\" in the context menu can undo it)")
    info["changes"] = changes

    # How it was made, its files, what happened
    params = meta.get("mix_generation_parameters") if isinstance(meta.get("mix_generation_parameters"), dict) else {}
    info["made"] = [f"{'MusicIP' if made_by_musicip(params) else 'Sound engine'}: {params.get('size', '?')} tracks, "
                    f"{describe_mix_parameters(params)}" if params else "No parameters recorded"]
    consistency = meta.get("consistency") if isinstance(meta.get("consistency"), dict) else {}
    readiness = meta.get("repair_readiness") if isinstance(meta.get("repair_readiness"), dict) else {}
    missing = int(consistency.get("missing_files") or 0)
    if not consistency:
        info["files"] = ["Not checked yet"]
    elif missing:
        info["files"] = [f"{missing} missing (checked {format_sidecar_ts(consistency.get('checked_ts'))})"]
        if readiness:
            info["files"].append(f"Repair: {readiness.get('reason') or readiness.get('status') or ''}")
    else:
        info["files"] = [f"All present (checked {format_sidecar_ts(consistency.get('checked_ts'))})"]
    info["history"] = build_mix_history_text(meta)
    return info


def build_mix_info_page(cache_path: str) -> str:
    return mix_info_page_text(mix_info_parts(cache_path))


def mix_info_page_text(info: dict) -> str:
    """All of the mix information on one page, top to bottom."""
    lines = [info_heading(info["title"]), info["facts"]] + ([info["from"]] if info["from"] else [])
    if info["about"]:
        lines += ["", info_heading("What it is about")] + info["about"]
    sound = info["values"] + ([info["rated"]] if info["rated"] else []) + info["sound"]
    if sound:
        lines += ["", info_heading("How it sounds")] + sound
    if info["changes"]:
        lines += ["", info_heading("Last tidy-up")] + info["changes"]
    lines += ["", info_heading("How it was made")] + info["made"]
    lines += ["", info_heading("Files")] + info["files"]
    lines += ["", info_heading("History"), info["history"]]
    return plain("\n".join(lines))


def mix_info_tabs(info: dict) -> list[dict]:
    """Overview | Sound (a chart of the ratings) | Course (each track's ratings) | Changes | History."""
    font = chart_font_path()
    text_in_charts = mix_assist_chart.can_draw_text(font)
    overview = [info["from"], ""] if info["from"] else []
    if info["about"]:
        overview += [info_heading("What it is about")] + info["about"] + [""]
    overview += [info_heading("How it was made")] + info["made"] + ["", info_heading("Files")] + info["files"]
    tabs = [{"title": "Overview", "text": "\n".join(overview)}]

    profile = info["profile"]
    sound = {"title": "Sound"}
    if profile:
        sound["image"] = chart_path("sound")
        render_sound_chart(profile, sound["image"], font)
        lines = ([] if text_in_charts else info["values"]) + [info["rated"]]
        if text_in_charts:
            lines.insert(0, "Each scale from 0 (left) to 10 (right): the bar is the mix's range, the dot its average.")
    else:
        lines = ["Not rated yet: the tracks are rated when the mix is checked."]
    sound["text"] = "\n".join(lines + ([""] + info["sound"] if info["sound"] else []))
    tabs.append(sound)

    course = (profile or {}).get("course") or []
    if len(course) >= 3:
        path = chart_path("course")
        render_course_chart(course, path, font)
        tabs.append({"title": "Course", "image": path,
                     "text": "Each track's ratings in the mix's order, from the first track (left) to the last: the "
                             "seven scales from 0 to 10 (left), the sounding year in white, on its own scale "
                             "(right).\n"
                             f"{info['rated']}"})

    if info["changes"]:
        changes = [info_heading("Last tidy-up")] + info["changes"]
    elif info["checked"]:
        changes = ["The last check found nothing to change."]
    else:
        changes = ["This mix hasn't been checked yet."]
    tabs.append({"title": "Changes", "text": "\n".join(changes)})
    tabs.append({"title": "History", "text": info["history"]})
    return tabs


def render_sound_chart(profile: dict, path: str, font: str) -> str:
    bars = []
    for key, color in zip(mix_assist_dimensions.ALL_KEYS, DIMENSION_COLORS):
        if key not in profile["values"]:
            continue
        average, low, high = profile["values"][key]
        scale = year_range([low, high]) if key == mix_assist_dimensions.ERA_KEY else (0, 10)
        bars.append(mix_assist_chart.Bar(dimension_name(key), low, average, high, mix_assist_chart.hex_color(color),
                                         f"{dimension_value_text(key, average)} ({dimension_range_text(key, low, high)})",
                                         scale))
    return mix_assist_chart.render_bars(path, bars, INFO_CHART_SIZE, font)


def course_chart_series(course: list[list]) -> dict:
    """What the course chart shows: the tracks, one series per dimension (None where a track isn't rated), the
    sounding-year scale; each series with its legend text (average and range)."""
    series = []
    for index, (key, color) in enumerate(zip(mix_assist_dimensions.ALL_KEYS, DIMENSION_COLORS)):
        values = [row[index] if index < len(row) else None for row in course]
        known = [value for value in values if value is not None]
        if not known:
            continue
        average = sum(known) / len(known)
        series.append({"key": key, "name": dimension_name(key), "color": color, "values": values,
                       "axis": "right" if key == mix_assist_dimensions.ERA_KEY else "left",
                       "legend": f"{dimension_value_text(key, average)} ({dimension_range_text(key, min(known), max(known))})"})
    years = [value for item in series if item["axis"] == "right" for value in item["values"] if value is not None]
    return {"tracks": list(range(1, len(course) + 1)), "series": series, "years": year_range(years)}


def render_course_chart(course: list[list], path: str, font: str) -> str:
    """All dimensions in one chart, track by track, as smooth curves: the seven scales on 0-10 (left), the
    sounding year on its own scale (right, white); the lines see-through where they cross."""
    data = course_chart_series(course)
    series = [mix_assist_chart.Series(item["name"], mix_assist_chart.hex_color(item["color"]), item["values"], item["axis"])
              for item in data["series"]]
    tracks = data["tracks"]
    texts = line_chart_texts(data, "Track 1", f"Track {tracks[-1]}", [item["legend"] for item in data["series"]])
    return mix_assist_chart.render_chart(path, tracks, series, INFO_CHART_SIZE, DRIFT_PLOT, (0, 10), data["years"],
                                         texts=texts, font_path=font, points=False, smooth=True, line_width=2,
                                         opacity=CHART_LINE_OPACITY)


def year_range(years: list[float]) -> tuple[int, int]:
    """A sounding-year scale around the years: on fives, with a little room, at least ten years."""
    low = (int(min(years) - 3) // 5) * 5 if years else 1960
    high = -(-int(max(years) + 3) // 5) * 5 if years else 2020
    return (low, max(high, low + 10))


def show_info_pages(heading: str, pages: list[tuple[str, str]]) -> None:
    """Pages, like tabs: a short list of pages; closing a page returns to the list."""
    choice = 0
    while True:
        choice = xbmcgui.Dialog().select(heading, [plain(title) for title, _text in pages], preselect=choice)
        if choice is None or choice < 0 or choice >= len(pages):
            return
        title, page = pages[choice]
        show_text_page(f"{heading}: {title}", page)


def selected_mix_cache_path() -> str:
    labels = [
        "ListItem.Property(MusicIP.CachePath)",
        "Container.ListItem.Property(MusicIP.CachePath)",
        "ListItem.Property(cache_path)",
        "Container.ListItem.Property(cache_path)",
    ]
    for label in labels:
        try:
            value = xbmc.getInfoLabel(label)
        except Exception:
            value = ""
        if value:
            return value.strip()
    return ""


def show_selected_mix_info() -> None:
    cache_path = selected_mix_cache_path()
    if not cache_path:
        notify("No saved mix is selected.", xbmcgui.NOTIFICATION_WARNING)
        return
    show_mix_info(cache_path)


def apply_saved_mix_info_metadata(list_item: xbmcgui.ListItem, cache_path: str) -> None:
    try:
        list_item.setProperty("MusicIP.CachePath", cache_path)
        list_item.setProperty("cache_path", cache_path)
        list_item.setProperty("InfoAction", addon_url(action="mix_info", cache_path=cache_path, nonce=new_nonce()))
        list_item.setProperty("MusicIP.InfoAction", addon_url(action="mix_info", cache_path=cache_path, nonce=new_nonce()))
    except Exception:
        pass

    try:
        message = build_mix_info_message(cache_path)
        list_item.setProperty("Plot", message)
        list_item.setProperty("plot", message)
        list_item.setProperty("Description", message)
    except Exception:
        message = ""

    try:
        tag = list_item.getMusicInfoTag()
        if hasattr(tag, "setComment") and message:
            tag.setComment(message)
    except Exception:
        pass


# --- A saved mix as a compilation album -----------------------------------------------------------------------
# Album fields from the mix's track metadata (its album artist is MusicIP), the seed song as the second text, and a
# collage of the covers in the mix as its picture, a wide one as its fanart. The service draws the collages in the
# background (run_mix_collage_tick in service.py); until then, and without enough covers, the seed's own cover and
# fanart are shown.

MIX_ALBUM_ARTIST = ADDON_NAME
COLLAGE_GAP = 4
COLLAGES = {  # kind -> size in pixels, grids (columns, rows) from the largest (with fewer covers the next), contrast
    "cover": ((800, 800), ((4, 4), (3, 3), (2, 2)), 0.7),
    "fanart": ((1920, 960), ((8, 4), (6, 3), (4, 2)), 0.55),  # a calmer background
}
COLLAGE_STYLE = "3"  # part of the file names: a change of the drawing draws all collages again


def mix_track_snapshot_list(meta: dict, tracks: list[str]) -> list[dict]:
    snapshots = build_sidecar_track_metadata_map(meta)
    return [snapshots.get(canonical_audio_path(track)) or {} for track in tracks]


def snapshot_artist(snapshot: dict) -> str:
    artist = snapshot.get("artist")
    return ", ".join(str(a) for a in artist) if isinstance(artist, list) else str(artist or "").strip()


def mix_album_fields(meta: dict, tracks: list[str]) -> dict:
    """The mix as a compilation album: its artists (the seed's first, then the most frequent), genres, middle
    release year, length, and the seed song with its cover and fanart."""
    snapshots = mix_track_snapshot_list(meta, tracks)
    seed = str(meta.get("seed") or (tracks[0] if tracks else ""))
    seed_snapshot = build_sidecar_track_metadata_map(meta).get(canonical_audio_path(seed)) or {}
    counts: dict[str, int] = {}
    for snapshot in snapshots:
        artist = snapshot_artist(snapshot)
        if artist:
            counts[artist] = counts.get(artist, 0) + 1
    seed_artist = snapshot_artist(seed_snapshot)
    artists = ([seed_artist] if seed_artist else []) + [
        artist for artist, _count in sorted(counts.items(), key=lambda item: -item[1]) if artist != seed_artist]
    genres: dict[str, int] = {}
    for snapshot in snapshots:
        for genre in snapshot.get("genre") or []:
            genres[str(genre)] = genres.get(str(genre), 0) + 1
    years = sorted(int(snapshot.get("year") or 0) for snapshot in snapshots if int(snapshot.get("year") or 0) > 0)
    title = str(seed_snapshot.get("title") or "").strip()
    seed_label = f"{seed_artist} – {title}" if seed_artist and title else title or (path_to_label(seed) if seed else "")
    return {
        "artists": artists,
        "genres": [genre for genre, _count in sorted(genres.items(), key=lambda item: -item[1])[:3]],
        "year": years[len(years) // 2] if years else 0,
        "duration": sum(int(snapshot.get("duration") or 0) for snapshot in snapshots),
        "seed_label": seed_label,
        "seed_thumb": str(seed_snapshot.get("thumbnail") or ""),
        "seed_fanart": str(seed_snapshot.get("fanart") or ""),
    }


def mix_artist_text(artists: list[str], shown: int = 3) -> str:
    """"A, B, C and 32 more": a mix has too many artists for one line."""
    if len(artists) <= shown:
        return ", ".join(artists)
    return f"{', '.join(artists[:shown])} and {len(artists) - shown} more"


def apply_mix_album_metadata(list_item: xbmcgui.ListItem, cache_path: str, tracks: list[str], meta: dict) -> dict:
    """Show the mix as a compilation album (skins show these fields in their album views and info panels).
    Returns the album fields."""
    fields = mix_album_fields(meta, tracks)
    try:
        tag = list_item.getMusicInfoTag()
        # No media type "album": Kodi would add its own "Information" (its album dialog) to the context menu, next
        # to the add-on's. The list is an album list anyway (setContent "albums").
        tag.setAlbumArtist(MIX_ALBUM_ARTIST)
        if fields["genres"]:
            tag.setGenres(fields["genres"])
        if fields["year"]:
            tag.setYear(fields["year"])
        if fields["duration"]:
            tag.setDuration(fields["duration"])
    except Exception as exc:
        log_mixing(f"Mix album fields for {cache_path!r}: {exc}", xbmc.LOGDEBUG)
    list_item.setProperty("Album_Type", "Mix")
    list_item.setProperty("Album_Label", MIX_ALBUM_ARTIST)
    description = [f"From: {fields['seed_label']}"] if fields["seed_label"] else []
    if fields["artists"]:
        description.append(f"Artists: {mix_artist_text(fields['artists'], shown=8)}")
    if description:
        list_item.setProperty("Album_Description", "\n".join(description))
    cover = existing_mix_collage(cache_path, tracks) or fields["seed_thumb"]
    art = {"thumb": cover, "icon": cover, "poster": cover} if cover else {}
    wide = existing_mix_collage(cache_path, tracks, "fanart")
    if wide:
        art.update(fanart=wide, landscape=wide)
    elif fields["seed_fanart"]:
        art["fanart"] = fields["seed_fanart"]
    if art:
        list_item.setArt(art)
    return fields


# AI Mix Assist adds what it knows of the mix: what it is about (the album description), and the sound of its
# last check in words, as the album's moods and styles.
ALBUM_MOOD_KEYS = ("energy", "mood", "danceability")
ALBUM_STYLE_KEYS = ("exploration", "making", "production", "form")


def dimension_word(key: str, value: float) -> str:
    dimension = next(d for d in mix_assist_dimensions.DIMENSIONS if d.key == key)
    return dimension.labels[max(0, min(4, int(round(value / 2.5))))]


def apply_mix_assist_album_metadata(list_item: xbmcgui.ListItem, meta: dict, album: dict) -> None:
    section = get_mix_assist_section(meta)
    intent = str(section.get("listener_intent") or section.get("intent") or "").strip()
    seed = f"From: {album['seed_label']}" if album.get("seed_label") else ""
    artists = f"Artists: {mix_artist_text(album['artists'], shown=8)}" if album.get("artists") else ""
    description = "\n".join(part for part in (intent, seed, artists) if part)
    if description:
        list_item.setProperty("Album_Description", plain(description))
    profile = section.get("profile") if isinstance(section.get("profile"), dict) else {}
    values = profile.get("values") if isinstance(profile.get("values"), dict) else {}
    for prop, keys in (("Album_Mood", ALBUM_MOOD_KEYS), ("Album_Style", ALBUM_STYLE_KEYS)):
        words = [dimension_word(key, values[key][0]) for key in keys if isinstance(values.get(key), list) and values[key]]
        if words:
            list_item.setProperty(prop, ", ".join(words))


def mix_collage_path(cache_path: str, tracks: list[str], kind: str = "cover") -> str:
    """One file per mix, track list and kind (cover, fanart): a changed mix gets new collages (and Kodi, which
    caches images by path, shows them)."""
    listing = "\n".join([COLLAGE_STYLE] + [canonical_audio_path(track) for track in tracks])
    key = hashlib.sha1(listing.encode("utf-8")).hexdigest()[:12]
    name = os.path.splitext(os.path.basename(cache_path))[0]
    return os.path.join(get_profile_dir(), "covers", f"{name}_{key}{'' if kind == 'cover' else '_' + kind}.jpg")


def existing_mix_collage(cache_path: str, tracks: list[str], kind: str = "cover") -> str:
    path = mix_collage_path(cache_path, tracks, kind)
    return path if os.path.isfile(path) else ""


def remove_old_mix_collages(cache_path: str, keep: list[str]) -> None:
    """The mix's collages for earlier track lists (exactly its own: one mix's name may begin another's)."""
    folder = os.path.join(get_profile_dir(), "covers")
    name = re.escape(os.path.splitext(os.path.basename(cache_path))[0])
    pattern = re.compile(rf"{name}_[0-9a-f]{{12}}(_fanart)?\.jpg")
    for file_name in os.listdir(folder) if os.path.isdir(folder) else []:
        path = os.path.join(folder, file_name)
        if pattern.fullmatch(file_name) and path not in keep:
            try:
                os.remove(path)
            except OSError:
                continue
            forget_cached_image(path)


def forget_cached_image(path: str) -> None:
    """Remove Kodi's cached copy of an image file that is gone (Kodi caches every picture it shows, by path)."""
    try:
        result = execute_jsonrpc("Textures.GetTextures", {
            "properties": [], "filter": {"field": "url", "operator": "is", "value": path}})
        for texture in result.get("textures") or []:
            execute_jsonrpc("Textures.RemoveTexture", {"textureid": texture["textureid"]})
    except Exception as exc:
        log_general(f"Could not remove Kodi's cached copy of {path!r}: {exc}", xbmc.LOGDEBUG)


def cover_image_file(thumbnail: str) -> str:
    """A readable file for a cover URL from Kodi's library: Kodi's cached copy, else the image file itself (covers
    embedded in music files are only readable once Kodi has cached them)."""
    if not thumbnail:
        return ""
    try:
        result = execute_jsonrpc("Textures.GetTextures", {
            "properties": ["cachedurl"], "filter": {"field": "url", "operator": "is", "value": thumbnail}})
        for texture in result.get("textures") or []:
            path = xbmcvfs.translatePath(f"special://thumbnails/{texture.get('cachedurl', '')}")
            if texture.get("cachedurl") and os.path.isfile(path):
                return path
    except Exception:
        pass
    inner = unquote(thumbnail[len("image://"):].rstrip("/")) if thumbnail.startswith("image://") else thumbnail
    return inner if os.path.splitext(inner)[1].lower() in (".jpg", ".jpeg", ".png") and os.path.isfile(inner) else ""


def mix_cover_files(meta: dict, tracks: list[str]) -> list[str]:
    """The readable covers of the mix, each once, in mix order, the seed's first."""
    seed = str(meta.get("seed") or "")
    thumbnails = [str(snapshot.get("thumbnail") or "") for snapshot in mix_track_snapshot_list(meta, [seed] + tracks)]
    files = []
    for thumbnail in dict.fromkeys(thumbnail for thumbnail in thumbnails if thumbnail):
        path = cover_image_file(thumbnail)
        if path and path not in files:
            files.append(path)
    return files


def pick_spread(items: list[str], count: int) -> list[str]:
    """The first item, then count - 1 more spread evenly over the rest."""
    if len(items) <= count:
        return list(items)
    rest = items[1:]
    return [items[0]] + [rest[round(i * (len(rest) - 1) / max(1, count - 2))] for i in range(count - 1)]


def collage_minimum(kind: str) -> int:
    """The fewest covers a collage of this kind is drawn with (its smallest grid)."""
    columns, rows = COLLAGES[kind][1][-1]
    return columns * rows


def draw_collage(covers: list[str], kind: str, path: str) -> bool:
    """A grid of covers (square cells, the first cover top left); False with too few covers or without Pillow."""
    try:
        from PIL import Image, ImageEnhance
    except Exception:
        return False
    (width, height), grids, contrast = COLLAGES[kind]
    columns, rows = next(((c, r) for c, r in grids if len(covers) >= c * r), (0, 0))
    if not columns:
        return False
    cell = min((width - (columns - 1) * COLLAGE_GAP) // columns, (height - (rows - 1) * COLLAGE_GAP) // rows)
    collage = Image.new("RGB", (width, height), (0, 0, 0))
    left0 = (width - columns * cell - (columns - 1) * COLLAGE_GAP) // 2
    top0 = (height - rows * cell - (rows - 1) * COLLAGE_GAP) // 2
    resample = getattr(Image, "LANCZOS", getattr(Image, "ANTIALIAS", 1))
    for index, cover in enumerate(pick_spread(covers, columns * rows)):
        try:
            image = Image.open(cover).convert("RGB")
        except Exception:
            continue
        side = min(image.size)
        left, top = (image.width - side) // 2, (image.height - side) // 2
        image = image.crop((left, top, left + side, top + side)).resize((cell, cell), resample)
        collage.paste(image, (left0 + (index % columns) * (cell + COLLAGE_GAP),
                              top0 + (index // columns) * (cell + COLLAGE_GAP)))
    if contrast != 1:  # softer: dozens of covers side by side are loud
        collage = ImageEnhance.Contrast(collage).enhance(contrast)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    collage.save(path, "JPEG", quality=88)
    return True


def cover_files_for_tracks(tracks: list[str]) -> list[str]:
    """The readable covers of songs (from the library), each once, in order."""
    thumbnails = []
    for track in tracks:
        try:
            metadata = get_track_metadata(track, allow_live_lookup=True, include_player_metadata=False)
        except Exception:
            continue
        thumbnails.append(str(metadata.get("thumbnail") or ""))
    files = []
    for thumbnail in dict.fromkeys(thumbnail for thumbnail in thumbnails if thumbnail):
        path = cover_image_file(thumbnail)
        if path and path not in files:
            files.append(path)
    return files


# A playing station's artwork: collages of the covers of the songs it has played (its playback history, the most
# recent first), drawn by the service as the history grows (service.py, refresh_station_artwork), so they follow the
# station as it drifts. The most recent one is the background of the Radio screen and of the add-on's screens.

STATION_HISTORY_SIZE = 100  # songs of a station's playback history kept
STATION_COLLAGE_SONGS = 48  # the most recent of them in its collages


def station_history_files(state: dict) -> list[str]:
    """The songs the station has played, the most recent first (at most STATION_COLLAGE_SONGS)."""
    history = [str(path) for path in state.get("history") or [] if path]
    return list(reversed(history))[:STATION_COLLAGE_SONGS]


def station_collage_paths(state: dict) -> tuple[str, str]:
    """(cover, fanart) for the station's playback history as it is now."""
    files = station_history_files(state)
    key = hashlib.sha1("\n".join([COLLAGE_STYLE] + files).encode("utf-8")).hexdigest()[:12]
    name = f"station_{int(state.get('playing_started_ts') or 0)}_{key}"
    folder = os.path.join(get_profile_dir(), "covers")
    return os.path.join(folder, f"{name}.jpg"), os.path.join(folder, f"{name}_fanart.jpg")


def make_station_collages(state: dict, covers: list[str] | None = None) -> dict:
    """Draw the station's collages (from covers, else the history's) and remove the older ones (of any station).
    Returns {"cover", "fanart"} (each "" when there were too few covers)."""
    if covers is None:
        covers = cover_files_for_tracks(station_history_files(state))
    cover, fanart = station_collage_paths(state)
    made = {}
    for kind, path in (("cover", cover), ("fanart", fanart)):
        redrawn = os.path.exists(path)  # drawn again with more covers: Kodi would show its cached copy
        made[kind] = path if draw_collage(covers, kind, path) else ""
        if redrawn:
            forget_cached_image(path)
    folder = os.path.dirname(cover)
    for name in os.listdir(folder) if os.path.isdir(folder) else []:
        path = os.path.join(folder, name)
        if re.fullmatch(r"station_\d+_[0-9a-f]{12}(_fanart)?\.jpg", name) and path not in made.values():
            try:
                os.remove(path)
            except OSError:
                continue
            forget_cached_image(path)
    return made


def song_fanart(song: str) -> str:
    """A song's fanart (its artist's): the player's while it plays the song (what the fullscreen player shows),
    else the library's; "" without one."""
    if not song:
        return ""
    try:
        if canonical_audio_path(xbmc.getInfoLabel("Player.Filenameandpath") or "") == canonical_audio_path(song):
            fanart = str(xbmc.getInfoLabel("Player.Art(fanart)") or "")
            if fanart:
                return fanart
    except Exception:
        pass
    try:
        return str(get_track_metadata(song, allow_live_lookup=True, include_player_metadata=False).get("fanart") or "")
    except Exception:
        return ""


def station_fanart(state: dict) -> str:
    """The playing station's background: its most recent collage; until it has one (too few songs played yet),
    the playing song's artist image."""
    path = str(state.get("station_fanart") or "")
    if path and os.path.isfile(path):
        return path
    favourite = find_radio_favourite(favourite_id=str(state.get("favourite_id") or "")) if state.get("favourite_id") else None
    return favourite_artwork(favourite, "fanart") or song_fanart(str(state.get("current_song") or ""))


def radio_background(state: dict, phase: str) -> str:
    """The Radio screen's background: while it scans, the snippet's artist image; while a station plays, the
    station's (station_fanart)."""
    if phase == "seeking":
        return song_fanart(str(get_discovery_state().get("current_song") or ""))
    return station_fanart(state) if phase == "playing" else ""


def discovery_fanart() -> str:
    """Discovery mode's background while it plays its snippets (not the radio's scan): the snippet's fanart."""
    state = get_discovery_state()
    if not state.get("enabled") or state.get("owner") == "radio":
        return ""
    return song_fanart(str(state.get("current_song") or ""))


# --- What plays, as the background of the add-on's screens ------------------------------------------------------
# While a mix, a station or Discovery plays, entries without a background of their own get one: the collage of
# the playing mix or station (Discovery: the snippet's artist image). Skins show the focused entry's.

# A mix still plays after it was edited: "More like this", "Less like this", "Remove from mix" change the mix but
# not Kodi's playlist, and a tidy-up leaves the playing song and the next one. So the playlist need not be the mix:
# most of the playlist must be in the mix, and much of the mix in the playlist (one library song that is also in a
# mix is not that mix playing).
PLAYING_MIX_SHARE = 0.8  # of the playlist's songs in the mix
PLAYING_MIX_COVERAGE = 0.5  # of the mix's songs in the playlist


def playlist_track_identity(file: str) -> str:
    """A playlist entry's song: its file, or the song of the add-on's own entry (a mix listing's
    plugin://...?action=play_track&path=..., which Kodi queues when a song of the listing is played)."""
    file = str(file or "")
    if file.startswith(f"plugin://{ADDON_ID}/") and "?" in file:
        query = dict(parse_qsl(file.split("?", 1)[1]))
        if query.get("action") == "play_track":
            file = query.get("path", "")
    return canonical_audio_path(file)


def match_playing_mix() -> tuple[str, float, float]:
    """(the mix that plays, the share of the playlist in it, the share of it in the playlist); ("", 0, 0) when no
    mix plays. While the radio or Discovery runs, theirs is the playlist. The current mix wins a tie (a saved mix
    with the same songs)."""
    if radio_phase() != "off" or get_discovery_state().get("enabled"):
        return "", 0.0, 0.0
    try:
        if not xbmc.Player().isPlayingAudio():
            return "", 0.0, 0.0
        items = execute_jsonrpc("Playlist.GetItems", {"playlistid": xbmc.PLAYLIST_MUSIC, "properties": ["file"]})
    except Exception:
        return "", 0.0, 0.0
    files = [playlist_track_identity(str(item.get("file") or "")) for item in (items or {}).get("items") or []]
    files = [file for file in files if file]
    if not files:
        return "", 0.0, 0.0
    best = ("", 0.0, 0.0)
    for cache_path in dict.fromkeys([get_current_mix_cache_path()] + list_saved_mix_cache_paths()):
        try:
            tracks = {canonical_audio_path(track) for track in load_mix_by_cache_path(cache_path)} if cache_path else set()
        except Exception:
            continue
        if not tracks:
            continue
        share = sum(1 for file in files if file in tracks) / len(files)
        coverage = len(tracks.intersection(files)) / len(tracks)
        if share >= PLAYING_MIX_SHARE and coverage >= PLAYING_MIX_COVERAGE and share + coverage > best[1] + best[2]:
            best = (cache_path, share, coverage)
    return best


def playing_mix_cache_path() -> str:
    """The mix that plays (the current mix or a saved mix, see match_playing_mix); "" otherwise."""
    return match_playing_mix()[0]


def playing_background() -> str:
    """The background for what plays: Discovery's snippet, the station's collage (else its song's artist image),
    the playing mix's collage; "" when nothing of the add-on's plays."""
    fanart = discovery_fanart()
    if fanart:
        return fanart
    if radio_phase() == "seeking":
        return radio_background(get_radio_state(), "seeking")
    if radio_phase() == "playing":
        state = get_radio_state()
        collage = str(state.get("station_fanart") or "")
        return collage if collage and os.path.isfile(collage) else song_fanart(str(state.get("current_song") or ""))
    cache_path = playing_mix_cache_path()
    if cache_path:
        return existing_mix_collage(cache_path, load_mix_by_cache_path(cache_path), "fanart")
    return ""


def apply_playing_background(handle: int, items: list) -> None:
    try:
        background = playing_background()
    except Exception as exc:
        log_general(f"No background for what plays: {exc}", xbmc.LOGDEBUG)
        return
    if not background:
        return
    xbmcplugin.setPluginFanart(handle, image=background)
    for _url, item, _folder in items:
        try:
            if not item.getArt("fanart"):
                item.setArt({"fanart": background})
        except Exception:
            pass


def make_mix_collage(cache_path: str) -> str:
    """Draw the mix's collages: the cover (4 x 4, or 3 x 3 / 2 x 2 with fewer covers) and the fanart (8 x 4, or
    6 x 3 / 4 x 2); older ones of the mix are removed. Returns the cover's path, or "" (too few covers, or no
    Pillow in Kodi's Python)."""
    tracks = load_mix_by_cache_path(cache_path)
    meta = get_saved_mix_metadata(cache_path, tracks)
    covers = mix_cover_files(meta, tracks)
    made = [path for path in (mix_collage_path(cache_path, tracks, kind) for kind in COLLAGES)
            if draw_collage(covers, "fanart" if path.endswith("_fanart.jpg") else "cover", path)]
    remove_old_mix_collages(cache_path, keep=made)
    cover = mix_collage_path(cache_path, tracks)
    return cover if cover in made else ""


def build_mix_playlist_item(track: str, metadata: dict, mix_position: int) -> xbmcgui.ListItem:
    """A music playlist entry with the mix label and metadata. mix_position 0 leaves out the number."""
    title = metadata.get("title") or path_to_label(track)
    label = format_mix_track_label(track, metadata, mix_position)
    list_item = xbmcgui.ListItem(label=label, offscreen=True)
    list_item.setProperty("MusicIP.OriginalTitle", str(title or ""))
    list_item.setProperty("MusicIP.DisplayTitle", str(label or ""))
    try:
        apply_music_metadata(
            list_item,
            label,
            artist=metadata.get("artist", ""),
            album=metadata.get("album", ""),
            year=parse_year(metadata.get("year")),
            duration=parse_duration_seconds(metadata.get("duration")),
            genres=metadata.get("genre"),
            track_number=mix_position,
        )
    except Exception:
        apply_music_metadata(list_item, label, track_number=mix_position)
    apply_music_path(list_item, track)  # a song to Kodi, with its file (roadmap I56)
    return list_item


def play_tracks_as_music_playlist(
    tracks: list[str],
    track_metadata_list: list[dict] | None = None,
    numbered: bool = True,
    station: bool = False,
    start: int = 0,
    offset: int = 0,
) -> list[xbmcgui.ListItem]:
    """Play the tracks as the music playlist. Anything but a station's own start (station) ends a playing station.
    start: the playlist position to begin with; offset: the seconds into that song (a resumed station)."""
    playable_tracks = [track for track in tracks if str(track or "").strip()]
    if not playable_tracks:
        raise MusicIPError("The generated mix contains no playable tracks.")
    if not station:
        end_playing_station("mix_started")

    if not isinstance(track_metadata_list, list) or len(track_metadata_list) != len(playable_tracks):
        track_metadata_list = collect_mix_track_metadata(playable_tracks, allow_live_lookup=False)
        enqueue_metadata_refresh_for_tracks(
            playable_tracks,
            metadata_list=track_metadata_list,
            reason_context="play_tracks_as_music_playlist",
        )

    playlist = xbmc.PlayList(xbmc.PLAYLIST_MUSIC)
    playlist.clear()

    items: list[xbmcgui.ListItem] = []
    for index, track in enumerate(playable_tracks):
        metadata = track_metadata_list[index] if index < len(track_metadata_list) else get_track_metadata(track)
        list_item = build_mix_playlist_item(track, metadata, index + 1 if numbered else 0)
        if index == start and offset > 0:
            list_item.setProperty("StartOffset", str(int(offset)))
        playlist.add(track, list_item)
        items.append(list_item)

    start = max(0, min(len(playable_tracks) - 1, int(start or 0)))
    if start:
        xbmc.Player().play(playlist, startpos=start)
    else:
        xbmc.Player().play(playlist)
    return items

def play_new_mix_if_idle(tracks: list[str]) -> bool:
    """Start a newly created mix, but never interrupt other media: not while anything plays or is paused."""
    try:
        if xbmc.Player().isPlaying():
            log_mixing("New mix not started: other media is playing.")
            return False
        play_tracks_as_music_playlist(tracks, collect_mix_track_metadata(tracks, allow_live_lookup=True))
    except Exception as exc:
        log_mixing(f"New mix could not be started: {exc}", xbmc.LOGWARNING)
        return False
    notify("Playing the new mix.")
    return True


def play_track(path: str) -> None:
    metadata = get_track_metadata(path)
    label = metadata['title'] or path_to_label(path)
    list_item = xbmcgui.ListItem(label=label, offscreen=True)
    apply_music_metadata(
        list_item,
        label,
        artist=metadata.get('artist', ''),
        album=metadata.get('album', ''),
        year=parse_year(metadata.get('year')),
        duration=parse_duration_seconds(metadata.get('duration')),
        genres=metadata.get('genre'),
    )
    apply_music_extra_properties(
        list_item,
        decade=str(metadata.get('decade') or ''),
        genres=metadata.get('genre'),
    )
    apply_track_detail_display(
        list_item,
        year=parse_year(metadata.get('year')),
        decade=str(metadata.get('decade') or ''),
        genres=metadata.get('genre'),
        duration=parse_duration_seconds(metadata.get('duration')),
    )
    apply_music_path(list_item, path)
    apply_music_artwork(
        list_item,
        thumbnail=metadata.get('thumbnail', ''),
        fanart=metadata.get('fanart', ''),
    )
    xbmcplugin.setResolvedUrl(HANDLE, True, list_item)


def open_settings() -> None:
    ADDON.openSettings()
    try:
        # Show changed settings in the list the user opened them from.
        xbmc.executebuiltin("Container.Refresh")
    except Exception:
        pass


# ---------------------------------------------------------------------------
# AI Mix Assist (docs/concept_ai_mix_assist.md): tidying up saved mixes on demand.
# ---------------------------------------------------------------------------

# The checks after the source: Character (the profile against the seed's) and Intent (the AI's judgement from a
# listening perspective), each with an Off (CHECK_OFF), for mixes and Radio separately; a mix or a favourite
# station can have its own. Character's levels, Focused ... Adventurous: the limit on a song's misfit, as a multiple
# of the seed's typical one (1.2 = the pilot's calibration). Intent's "Accept borderline": songs the AI calls
# borderline pass too (until 2026-10-29 only the level Adventurous did that).
CHARACTER_LIMITS = (1.0, 1.1, 1.2, 1.35, 1.5)  # default: Balanced
CHECK_OFF = -1
MIX_ASSIST_SECTION = "mix_assist"
MIX_ASSIST_MESSAGES = {
    mix_assist_claude.NOT_FOUND: "The checks need the Claude Code CLI. Install it, or set its path in the settings.",
    mix_assist_claude.NOT_LOGGED_IN: "Checks paused: Claude Code's login has expired or is missing. "
                                     "Run \"claude auth login\" in a terminal to log in again.",
    mix_assist_claude.USAGE_LIMIT: "Checks: Claude's usage limit is reached. Please try again later.",
    mix_assist_claude.TIMEOUT: "Checks: Claude did not answer in time.",
    mix_assist_claude.FAILED: "Checks: Claude could not judge this mix.",
}
# A failure of the account (mix_assist_claude.STOPS_ALL) stays on screen longer than Kodi's 5 s: the checks stay
# off until the listener acts or the limit resets, and a short toast was easily missed (F64).
MIX_ASSIST_ACCOUNT_MESSAGE_SECONDS = 20


def notify_mix_assist_error(kind: str, exc: Exception, level) -> None:
    seconds = MIX_ASSIST_ACCOUNT_MESSAGE_SECONDS if kind in mix_assist_claude.STOPS_ALL else 5
    notify(MIX_ASSIST_MESSAGES.get(kind, str(exc)), level, seconds)


def character_limit(index) -> float | None:
    """The limit of a Character level; None when Character is off."""
    try:
        index = int(index)
    except (TypeError, ValueError):
        index = 2
    return None if index == CHECK_OFF else CHARACTER_LIMITS[max(0, min(len(CHARACTER_LIMITS) - 1, index))]


def mix_accepts_borderline() -> bool:
    """Mixing > Intent > "Accept borderline"."""
    return get_setting_bool("mix_intent_borderline", False)


def station_accepts_borderline(settings: dict | None = None) -> bool:
    """Radio > Intent > "Accept borderline" (a favourite's own, if it has one)."""
    if isinstance(settings, dict) and isinstance(settings.get("borderline"), bool):
        return settings["borderline"]
    return get_setting_bool("radio_intent_borderline", False)


def get_mix_assist_strictness() -> tuple[float | None, bool]:
    """Mixing's Character limit (None: off) and whether Intent accepts borderline songs."""
    return character_limit(get_setting_int("mix_assist_mix_strictness", 2)), mix_accepts_borderline()


def get_station_strictness(settings: dict | None = None) -> tuple[float | None, bool]:
    """Radio's Character limit (None: off) and whether Intent accepts borderline songs, for the first songs and
    every refill. A favourite station's own settings (state["settings"]) take their place."""
    return character_limit(station_setting_index(settings, "openness")), station_accepts_borderline(settings)


def station_checks_on(settings: dict | None = None) -> bool:
    """Whether Character or Intent is on for a station."""
    return not (station_setting_index(settings, "openness") == CHECK_OFF
                and station_setting_index(settings, "perspective") == CHECK_OFF)


def station_setting_index(settings: dict | None, key: str) -> int:
    """A station's own "openness" (Character), "drift", "perspective" (Intent), "variety" or "rejectsize" (a
    favourite's), else the Radio setting."""
    if isinstance(settings, dict) and isinstance(settings.get(key), int) and not isinstance(settings.get(key), bool):
        return settings[key]
    if key == "variety":
        return get_radio_variety()
    if key == "rejectsize":
        return get_radio_reject_size()
    if key == "openness":
        return get_setting_int("mix_assist_station_strictness", 2)
    if key == "perspective":
        return get_setting_int("mix_assist_station_perspective", 0)
    return get_setting_int("mix_assist_radio_drift", 1)


# A playing station follows its settings at once (the listener's wish, 2026-11-20; before, a change applied from its
# next refill, and songs per refill from the next station): the service compares what the station's songs are chosen
# with, tick by tick (service.follow_station_settings).
STATION_SETTING_NAMES = (("checks", "Checks"), ("variety", "Variety"), ("rejectsize", "Artists"),
                         ("openness", "Character"), ("drift", "Drift"), ("perspective", "Intent"),
                         ("borderline", "Accept borderline"), ("batch", "Songs per refill"))


def station_settings_now(settings: dict | None, assisted: bool) -> dict:
    """What a playing station's songs are chosen with, as set now: its own settings (a favourite's) or Radio's, songs
    per refill, and whether the checks are on (assisted: mix_assist_for_radio)."""
    return {"checks": bool(assisted),
            "variety": max(0, min(9, station_setting_index(settings, "variety"))),
            "rejectsize": max(0, min(20, station_setting_index(settings, "rejectsize"))),
            "openness": station_setting_index(settings, "openness"),
            "drift": max(0, min(2, station_setting_index(settings, "drift"))),
            "perspective": station_setting_index(settings, "perspective"),
            "borderline": station_accepts_borderline(settings),
            "batch": get_radio_batch_size()}


def station_setting_text(key: str, value) -> str:
    """One of station_settings_now's values as the listener knows it ("Focused", "Drift slowly", ...)."""
    if value is None:
        return "not recorded"
    if key in ("checks", "borderline"):
        return "on" if value else "off"
    if key == "rejectsize":
        return artist_rule_label(int(value))
    if key == "openness":
        return mix_openness_label(int(value))
    if key == "drift":
        return RADIO_DRIFT_LABELS[max(0, min(2, int(value)))]
    if key == "perspective":
        return perspective_label(int(value))
    return str(value)


def station_setting_changes(before: dict, now: dict) -> list[str]:
    """"Character: Balanced » Focused" for each setting that differs."""
    return [f"{name}: {station_setting_text(key, before.get(key))} {ARROW} {station_setting_text(key, now.get(key))}"
            for key, name in STATION_SETTING_NAMES if before.get(key) != now.get(key)]


def station_setting_labels(now: dict) -> dict:
    """The settings as Station information shows them (as the "started" event records them)."""
    return {"parameters": describe_mix_parameters({"variety": now.get("variety", 0),
                                                   "rejectsize": now.get("rejectsize", 0)}),
            "assisted": bool(now.get("checks")), "openness": station_setting_text("openness", now.get("openness")),
            "drift": station_setting_text("drift", now.get("drift")),
            "perspective": station_setting_text("perspective", now.get("perspective")), "batch": now.get("batch")}


def mix_assist_cache_path() -> str:
    return os.path.join(get_profile_dir(), "mixassist", "ratings.db")


# Which model and effort the AI works with (Settings > Advanced > Claude Code; roadmap I43): the listener weighs
# quality against speed and the subscription's usage, for ratings and for the checks separately.
AI_PURPOSE_SETTINGS = {"rating": ("mix_assist_rating_model", "mix_assist_rating_effort"),
                       "checks": ("mix_assist_check_model", "mix_assist_check_effort")}


def ai_model(purpose: str) -> str:
    models = mix_assist_claude.MODELS
    return models[max(0, min(len(models) - 1, get_setting_int(AI_PURPOSE_SETTINGS[purpose][0], 0)))]


def ai_effort(purpose: str) -> str:
    efforts = mix_assist_claude.EFFORTS
    default = efforts.index(mix_assist_claude.DEFAULT_EFFORT)
    return efforts[max(0, min(len(efforts) - 1, get_setting_int(AI_PURPOSE_SETTINGS[purpose][1], default)))]


def ai_choice_text() -> str:
    """The models and efforts in use, for the log."""
    return (f"ratings {ai_model('rating')} at {ai_effort('rating')} effort, checks {ai_model('checks')} at "
            f"{ai_effort('checks')} effort")


def mix_assist_store():
    """The rating cache for the rating model in use (ratings by another model are rated again when needed), with
    the verdicts of the checks' model and effort in use (roadmap I41)."""
    return mix_assist_cache.RatingCache(mix_assist_cache_path(), model=ai_model("rating"),
                                        verdict_tag=f"{ai_model('checks')}/{ai_effort('checks')}")


# Character's fixed scale for a seed (F40): its nearest songs by sound that have a rating, so a loose candidate
# list is measured as a cohesive one would be (mixassist.assist.character_scale). Kept per seed while Kodi runs.
CHARACTER_SCALE_SONGS = 120
CHARACTER_SCALE_UNITS = 35
CHARACTER_SCALES: dict[str, list] = {}


def character_reference(seed: str, store, recorded: dict | None = None) -> list[dict]:
    """The ratings of the seed's nearest songs by sound (at most CHARACTER_SCALE_UNITS, an album once, not the
    seed's own); [] when the sound engine can't say."""
    key = normalize_track_identity(seed).lower()
    if key in CHARACTER_SCALES:
        return CHARACTER_SCALES[key]
    started = time.time()
    try:
        answer = soundprint.neighbours(soundprint_data(), kodi_userdata(), seed, CHARACTER_SCALE_SONGS, 0, 0,
                                       in_order=True)
        paths = [song["path"] for song in answer["songs"]]
        units = resolve_units([seed] + paths, recorded)
    except Exception as exc:
        log_ai(f"Character's fixed scale for {seed!r}: none ({exc}); the tracks' own scale is used.")
        return []
    seen, entries = {units[0]["key"]}, []
    for unit in units[1:]:
        if unit["key"] in seen:
            continue
        seen.add(unit["key"])
        entry = store.get(unit["key"])
        if entry:
            entries.append(entry)
            if len(entries) >= CHARACTER_SCALE_UNITS:
                break
    log_ai(f"Character's fixed scale for {seed!r}: {len(entries)} rated unit(s) among its nearest {len(paths)} songs "
           f"by sound, in {time.time() - started:.1f} s"
           + ("." if len(entries) >= mix_assist.SCALE_MIN_ENTRIES
              else f"; fewer than {mix_assist.SCALE_MIN_ENTRIES}: the tracks' own scale is used."))
    if len(CHARACTER_SCALES) > 200:
        CHARACTER_SCALES.clear()
    CHARACTER_SCALES[key] = entries
    return entries


def mix_assist_ask():
    """ask(system_prompt, schema, message) through the CLI, with the model and effort chosen for its purpose: the
    rating prompt gets the ratings' choice, every other prompt (the checks, the playback screen's notes) the checks'.
    A caller may ask for less effort, for tools (mix_assist_claude.WEB_TOOLS) and for a shorter timeout."""
    cli = mix_assist_claude.find_cli(get_setting("mix_assist_cli_path", "").strip())
    if not cli:
        raise mix_assist_claude.ClaudeError(mix_assist_claude.NOT_FOUND, "The Claude CLI was not found.")
    rating_prompt = mix_assist_dimensions.build_system_prompt()
    choices = {purpose: (ai_model(purpose), ai_effort(purpose)) for purpose in AI_PURPOSE_SETTINGS}

    def ask(system_prompt: str, schema: dict, message: str, effort: str = "", tools: tuple = (),
            timeout: int = 0) -> dict:
        model, chosen = choices["rating" if system_prompt == rating_prompt else "checks"]
        return mix_assist_claude.ask(cli, system_prompt, schema, message, model=model, effort=effort or chosen,
                                     timeout=timeout or mix_assist_claude.DEFAULT_TIMEOUT, tools=tools)
    return ask


def get_mix_assist_section(meta: dict) -> dict:
    section = meta.get(MIX_ASSIST_SECTION)
    return dict(section) if isinstance(section, dict) else {}


def mix_assist_track_metadata(meta: dict) -> dict[str, dict]:
    """Recorded track metadata, keyed the way mixassist.library looks it up."""
    raw = meta.get("track_metadata_by_path")
    if not isinstance(raw, dict):
        return {}
    return {str(key).replace("\\", "/").lower(): value for key, value in raw.items() if isinstance(value, dict)}


MIX_ASSIST_STEPS = ["Looking up the tracks", "Rating new music", "Working out what this mix is about",
                    "Finding replacements", "Checking the replacements"]


def mix_assist_step_reporter(progress, steps: list[str], start: int = 0, end: int = 100, check=None):
    """progress(text[, fraction]) for mixassist that moves a BackgroundProgress bar from start to end % along the
    steps; a text such as "Checking the replacements: rating new music (2 of 5)" belongs to the step it starts with,
    and fraction (0..1) moves the bar within that step. check() runs first every time (e.g. to stop when Kodi shuts
    down)."""
    def report(text: str, fraction: float = 0.0) -> None:
        if check:
            check()
        if progress:
            step = next((index + 1 for index, name in enumerate(steps) if text.startswith(name)), 0)
            position = step + (max(0.0, min(1.0, fraction)) if step else 0.0)
            progress(start + int((end - start) * position / (len(steps) + 1)), text)
    return report


def compute_mix_assist_plan(tracks: list[str], meta: dict, progress=None, find_replacements: bool = True) -> dict:
    """The AI Mix Assist plan for a mix (changes nothing). progress(text) is called at each step."""
    section = get_mix_assist_section(meta)
    recorded = mix_assist_track_metadata(meta)
    ask = mix_assist_ask()
    store = mix_assist_store()
    strictness, borderline = mix_strictness_for(meta)
    perspective = perspective_key(mix_perspective_index(meta))
    try:
        return mix_assist.tidy_up(
            tracks, store, ask,
            resolve=lambda paths: resolve_units(paths, recorded),
            fetch_mix=fetch_mix,
            intent=str(section.get("listener_intent") or ""),
            stated_intent=stated_mix_intent(section, tracks[0] if tracks else "", perspective),
            strictness=strictness,
            artist_window=mix_reject_size_for(meta),
            model=ai_model("rating"),
            progress=progress,
            find_replacements=find_replacements,
            accept_borderline=borderline,
            perspective=perspective,
            scale_entries=character_reference(tracks[0], store, recorded) if strictness is not None and tracks else (),
        )
    finally:
        store.close()


def stated_mix_intent(section: dict, seed: str, perspective: str | None) -> str:
    """What the AI stated earlier about this mix's seed, when it still applies (roadmap I7 for mixes): stated by the
    AI (not the listener's words), from the same perspective, for the same seed. "" otherwise: then it is stated
    anew. Mixes checked before 2026-11-12 don't record their seed and are described once more."""
    if perspective is None or section.get("intent_source") != "ai" or not str(section.get("intent") or "").strip():
        return ""
    if str(section.get("intent_perspective") or "") != perspective or not seed:
        return ""
    if normalize_track_identity(str(section.get("intent_seed") or "")) != normalize_track_identity(seed):
        return ""
    return str(section["intent"])


def record_mix_assist_result(cache_path: str, original: list[str], plan: dict, automatic: bool) -> bool:
    """Save the plan's track list (if anything changed), record the result in the sidecar and the history.
    Returns whether the saved mix changed."""
    changed = bool(plan["changes"] or plan["removed"])
    if changed:
        save_mix_by_cache_path(cache_path, plan["paths"])
    meta = get_saved_mix_metadata(cache_path, plan["paths"] if changed else original)
    section = get_mix_assist_section(meta)
    rows = {row["position"]: row for row in plan["rows"]}
    removed = [rows[position] for position in plan["removed"] if position in rows]
    section.update({
        "checked_ts": int(time.time()),
        "intent": plan["intent"],
        "intent_source": plan["intent_source"],
        "intent_perspective": plan.get("perspective", mix_assist_checks.DEFAULT_PERSPECTIVE),
        "intent_seed": original[0] if original else "",  # the song the intent was stated from (stated_mix_intent)
        "replaced": [
            {"old": change["old"], "old_label": change["old_label"], "new": change["new"],
             "new_label": change["new_label"], "reason": change["reason"]}
            for change in plan["changes"]
        ],
        "removed": [row["unit"]["label"] for row in removed],
        "rebuild_suggested": bool(plan["rebuild_suggested"]),
    })
    section.pop("not_fitting", None)
    replaced_positions = {change["position"] for change in plan["changes"]}
    profile = mix_sound_profile(plan["rows"], {row["position"] for row in plan["rows"]
                                               if row["position"] not in replaced_positions
                                               and row["position"] not in plan["removed"]})
    if profile:
        profile["course"] = mix_course(plan)
        profile["tracks_key"] = mix_tracks_key(plan["paths"] if changed else original)
        section["profile"] = profile
    if changed:
        section["previous_tracks"] = list(original)
    named = bool(plan.get("name")) and plan["name"] != section.get("ai_name") and not section.get("ai_name_fixed")
    if named:
        section["ai_name"] = plan["name"]
    meta[MIX_ASSIST_SECTION] = section
    save_json_file(mix_meta_path_from_cache_path(cache_path), meta)
    if plan["changes"]:
        record_track_origins(cache_path, [change["new"] for change in plan["changes"]], "ai",
                             [ai_replacement_note(change) for change in plan["changes"]])
    if named and mix_naming_enabled() and not own_mix_name(meta):
        record_mix_history(cache_path, "named", name=plan["name"])
    record_mix_history(
        cache_path, "ai_tidy_up", automatic=automatic, intent=plan["intent"], judged=len(plan["rows"]),
        perspective=plan.get("perspective", mix_assist_checks.DEFAULT_PERSPECTIVE),
        replaced=[{"old": change["old_label"], "new": change["new_label"], "reason": change["reason"]}
                  for change in plan["changes"]],
        removed=[{"track": row["unit"]["label"], "reason": row.get("reason") or row.get("why", "")} for row in removed],
    )
    return changed


def run_mix_assist_on_saved_mix(cache_path: str) -> dict:
    """Tidy up a saved mix on request: replace the tracks that don't fit what it is about. Returns the plan."""
    tracks = load_mix_by_cache_path(cache_path)
    if len(tracks) < 2:
        raise MusicIPError("This mix is too short to tidy up.")
    meta = get_saved_mix_metadata(cache_path, tracks)
    if mix_checks_off(meta):
        raise MusicIPError("Character and Intent are both off for this mix: there is nothing to check.")
    with BackgroundProgress("Checking the mix") as progress:
        plan = compute_mix_assist_plan(tracks, meta, progress=mix_assist_step_reporter(progress, MIX_ASSIST_STEPS))
    record_mix_assist_result(cache_path, tracks, plan, automatic=False)
    return plan


def mix_assist_result_message(plan: dict) -> str:
    replaced, removed = len(plan["changes"]), len(plan["removed"])
    if not replaced and not removed:
        return "Checks: every track fits."
    parts = []
    if replaced:
        parts.append(f"{replaced} track{'s' if replaced != 1 else ''} didn't fit and {'were' if replaced != 1 else 'was'} replaced")
    if removed:
        parts.append(f"{removed} without a fitting replacement {'were' if removed != 1 else 'was'} removed")
    return "Checks: " + ", ".join(parts) + "."


def undo_mix_assist_on_saved_mix(cache_path: str) -> int:
    meta = get_saved_mix_metadata(cache_path, load_mix_by_cache_path(cache_path))
    section = get_mix_assist_section(meta)
    previous = section.get("previous_tracks")
    if not isinstance(previous, list) or not previous:
        raise MusicIPError("There are no changes of the checks to undo.")
    save_mix_by_cache_path(cache_path, [str(track) for track in previous])
    meta = get_saved_mix_metadata(cache_path, previous)
    section = get_mix_assist_section(meta)
    for key in ("previous_tracks", "replaced", "removed"):
        section.pop(key, None)
    meta[MIX_ASSIST_SECTION] = section
    save_json_file(mix_meta_path_from_cache_path(cache_path), meta)
    record_mix_history(cache_path, "ai_undone", tracks=len(previous))
    return len(previous)


def edit_mix_assist_intent(cache_path: str) -> bool:
    """Let the listener write what the mix is about; an empty text goes back to the AI's statement."""
    meta = get_saved_mix_metadata(cache_path, load_mix_by_cache_path(cache_path))
    section = get_mix_assist_section(meta)
    current = str(section.get("listener_intent") or section.get("intent") or "")
    value = ask_text("What is this mix about?", plain(current))
    if value is None:  # cancelled
        return False
    value = value.strip()
    if value == current.strip() or (not value and not section.get("listener_intent")):
        return False
    if value:
        section["listener_intent"] = value
    else:
        section.pop("listener_intent", None)
    meta[MIX_ASSIST_SECTION] = section
    save_json_file(mix_meta_path_from_cache_path(cache_path), meta)
    record_mix_history(cache_path, "intent_edited", text=value)
    return True


def build_mix_assist_action(action: str, cache_path: str) -> str:
    return f"RunPlugin({addon_url(action=action, cache_path=cache_path, nonce=new_nonce())})"


# --- AI Mix Assist for new mixes: queued by the plugin, done by the service in the background ---------------

def mix_assist_for_new_mixes() -> bool:
    """Setting "Keep new mixes on track"."""
    return get_setting_bool("mix_assist_auto_new_mixes", True)


def mix_assist_for_more_like_this() -> bool:
    """Setting "Keep 'More like this' on track"."""
    return get_setting_bool("mix_assist_auto_more_like_this", True)


def report_automatic_mix_assist_error(exc: Exception) -> None:
    """Automatic checks stay quiet without the Claude CLI (AI Mix Assist is optional); other problems are shown."""
    kind = getattr(exc, "kind", "")
    log_ai(f"Checks: {kind}: {exc}", xbmc.LOGWARNING if kind == mix_assist_claude.NOT_FOUND else xbmc.LOGERROR)
    if kind != mix_assist_claude.NOT_FOUND:
        notify_mix_assist_error(kind, exc, xbmcgui.NOTIFICATION_WARNING)


MORE_LIKE_THIS_STEPS = ["Looking up the tracks", "Rating new music", "Checking the new tracks"]


def check_more_like_this(cache_path: str, tracks: list[str], selected: int, candidates: list[str], count: int,
                         progress=None) -> dict | None:
    """AI Mix Assist for "More like this": the candidates are measured against the selected song (tracks[selected]),
    not the whole mix. progress is the action's BackgroundProgress (this is its second half). None if it couldn't
    run; then the first candidates are inserted unchecked."""
    meta = get_saved_mix_metadata(cache_path, tracks)
    window = mix_reject_size_for(meta)
    try:
        ask = mix_assist_ask()
        store = mix_assist_store()
        strictness, borderline = mix_strictness_for(meta)
        recorded = mix_assist_track_metadata(meta)
        perspective = perspective_key(mix_perspective_index(meta))
        try:
            return mix_assist.choose_additions(
                tracks[selected], candidates, count, store, ask,
                resolve=lambda paths: resolve_units(paths, recorded),
                before=tracks[max(0, selected + 1 - window):selected + 1], after=tracks[selected + 1:selected + 1 + window],
                strictness=strictness,
                artist_window=window,
                model=ai_model("rating"),
                progress=mix_assist_step_reporter(progress, MORE_LIKE_THIS_STEPS, start=60),
                accept_borderline=borderline,
                perspective=perspective,
                scale_entries=character_reference(tracks[selected], store, recorded) if strictness is not None else (),
                # on the mix's seed: what the AI stated about it before (I7), not stated again
                intent=stated_mix_intent(get_mix_assist_section(meta), tracks[selected], perspective),
            )
        finally:
            store.close()
    except mix_assist_claude.ClaudeError as exc:
        report_automatic_mix_assist_error(exc)
        return None


# --- AI Mix Assist per mix: openness and description, chosen in the generate dialog or later -------------

MIX_OPENNESS_OFF = CHECK_OFF
MIX_OPENNESS_LABELS = ("Focused", "Close", "Balanced", "Open", "Adventurous")
MIX_ASSIST_DIALOG_FIRST = 4  # the generate dialog's lines for AI Mix Assist follow the mix's four lines
PENDING_MIX_ASSIST_CHOICES: dict[str, dict] = {}  # mix_cache_key -> choices made in the dialog, until the mix is stored


def mix_openness_label(index: int) -> str:
    if index == MIX_OPENNESS_OFF:
        return "Off"
    return MIX_OPENNESS_LABELS[max(0, min(len(MIX_OPENNESS_LABELS) - 1, index))]


def default_mix_openness() -> int:
    """Mixing's Character level (CHECK_OFF: off)."""
    index = get_setting_int("mix_assist_mix_strictness", 2)
    return index if index == CHECK_OFF else max(0, min(len(MIX_OPENNESS_LABELS) - 1, index))


def mix_openness_index(meta: dict) -> int:
    """This mix's Character level: its own choice ("character"; older mixes kept it as "openness", whose Off switched
    every check off), else the setting. CHECK_OFF: Character is off."""
    section = get_mix_assist_section(meta)
    for key in ("character", "openness"):
        if key in section:
            try:
                index = int(section[key])
            except (TypeError, ValueError):
                break
            return index if index == CHECK_OFF else max(0, min(len(MIX_OPENNESS_LABELS) - 1, index))
    return default_mix_openness()


def mix_checks_off(meta: dict) -> bool:
    """Whether Character and Intent are both off for a mix."""
    return mix_openness_index(meta) == CHECK_OFF and mix_perspective_index(meta) == CHECK_OFF


# Listening perspectives: from which point of view the AI states what a mix or station is about and judges its
# tracks (mixassist.checks.PERSPECTIVES, in this order). Settings "Mix perspective" and "Station perspective"; a mix
# or a favourite station can have its own.
PERSPECTIVE_LABELS = ("Mixed", "Technical", "Emotional", "Cultural", "Functional", "Lyrical", "Epoch")
PERSPECTIVE_HINTS = ("intention and qualities", "how it is made", "what the artist expresses", "where it comes from",
                     "what it is for", "what the words say", "what was in the air when it came out")


def perspective_index(index) -> int:
    """A perspective's number, or CHECK_OFF (Intent is off)."""
    try:
        index = int(index)
    except (TypeError, ValueError):
        return 0
    return CHECK_OFF if index == CHECK_OFF else max(0, min(len(PERSPECTIVE_LABELS) - 1, index))


def perspective_label(index) -> str:
    index = perspective_index(index)
    return "Off" if index == CHECK_OFF else PERSPECTIVE_LABELS[index]


def perspective_key(index) -> str | None:
    """mixassist's name of a perspective ("mixed", "technical", ...); None when Intent is off."""
    index = perspective_index(index)
    return None if index == CHECK_OFF else mix_assist_checks.PERSPECTIVES[index]


def default_mix_perspective() -> int:
    return perspective_index(get_setting_int("mix_assist_mix_perspective", 0))


def mix_perspective_index(meta: dict) -> int:
    """This mix's Intent: its own perspective (CHECK_OFF: off), else the setting. An older mix whose openness was Off
    has every check off."""
    section = get_mix_assist_section(meta)
    if "perspective" in section:
        return perspective_index(section["perspective"])
    if "character" not in section and str(section.get("openness")) == str(CHECK_OFF):
        return CHECK_OFF
    return default_mix_perspective()


def select_perspective(heading: str, current: int, default: int) -> int | None:
    """Off or one of the perspectives; None when cancelled."""
    options = [CHECK_OFF] + list(range(len(PERSPECTIVE_LABELS)))
    labels = ["Off: no AI judgement" + (" (default)" if default == CHECK_OFF else "")] + [
        f"{label}: {hint}" + (" (default)" if index == default else "")
        for index, (label, hint) in enumerate(zip(PERSPECTIVE_LABELS, PERSPECTIVE_HINTS))]
    current = perspective_index(current)
    choice = xbmcgui.Dialog().select(heading, labels, preselect=options.index(current) if current in options else 1)
    if choice is None or choice < 0 or choice >= len(labels):
        return None
    return options[choice]


def mix_strictness_for(meta: dict) -> tuple[float | None, bool]:
    """A mix's Character limit (None: off) and whether Intent accepts borderline songs."""
    return character_limit(mix_openness_index(meta)), mix_accepts_borderline()


def mix_assist_dialog_lines(params: dict) -> list[str]:
    openness = int(params.get("assist_openness", default_mix_openness()))
    intent = str(params.get("assist_intent") or "").strip()
    perspective = perspective_index(params.get("assist_perspective", default_mix_perspective()))
    return [f"Character: {mix_openness_label(openness)}",
            f"Intent: {perspective_label(perspective)}",
            plain(f"What this mix is about: {shorten(intent, 50) if intent else '<worked out by the AI>'}")]


def shorten(text: str, length: int) -> str:
    return text if len(text) <= length else text[:length - 1].rstrip() + "..."


def edit_mix_assist_dialog_choice(params: dict, line: int) -> dict:
    updated = dict(params)
    if line == 0:
        current = int(updated.get("assist_openness", default_mix_openness()))
        choice = select_mix_openness("Character of this mix", current)
        if choice is not None:
            updated["assist_openness"] = choice
    elif line == 1:
        current = perspective_index(updated.get("assist_perspective", default_mix_perspective()))
        choice = select_perspective("Intent of this mix", current, default_mix_perspective())
        if choice is not None:
            updated["assist_perspective"] = choice
    else:
        value = ask_text("What is this mix about?", str(updated.get("assist_intent") or ""))
        if value is not None:
            updated["assist_intent"] = value.strip()
    return updated


def select_mix_openness(heading: str, current: int) -> int | None:
    """Off or one of the Character levels; None when cancelled."""
    options = [CHECK_OFF] + list(range(len(MIX_OPENNESS_LABELS)))
    labels = ["Off: the profile isn't compared" + (" (default)" if default_mix_openness() == CHECK_OFF else "")] + [
        label + (" (default)" if index == default_mix_openness() else "") for index, label in enumerate(MIX_OPENNESS_LABELS)]
    choice = xbmcgui.Dialog().select(heading, labels, preselect=options.index(current) if current in options else 0)
    if choice is None or choice < 0:
        return None
    return options[choice]


def remember_mix_assist_choices(key: str, params: dict) -> None:
    """Keep the dialog's AI Mix Assist choices until the new mix is stored (queue_mix_assist_for_new_mix).
    key: mix_cache_key() of the seed and size."""
    choices = {}
    if "assist_openness" in params and int(params["assist_openness"]) != default_mix_openness():
        choices["character"] = int(params["assist_openness"])
    if "assist_perspective" in params and perspective_index(params["assist_perspective"]) != default_mix_perspective():
        choices["perspective"] = perspective_index(params["assist_perspective"])
    if str(params.get("assist_intent") or "").strip():
        choices["listener_intent"] = str(params["assist_intent"]).strip()
    if choices:
        PENDING_MIX_ASSIST_CHOICES[key] = choices
    else:
        PENDING_MIX_ASSIST_CHOICES.pop(key, None)


def apply_mix_assist_choices(cache_path: str, tracks: list[str]) -> None:
    meta = get_saved_mix_metadata(cache_path, tracks)
    choices = PENDING_MIX_ASSIST_CHOICES.pop(mix_cache_key(str(meta.get("seed") or ""), int(meta.get("size") or 0)),
                                             None)
    if not choices:
        return
    section = get_mix_assist_section(meta)
    section.update(choices)
    meta[MIX_ASSIST_SECTION] = section
    save_json_file(mix_meta_path_from_cache_path(cache_path), meta)
    record_mix_history(cache_path, "assist_settings", at_creation=True,
                       openness=mix_openness_label(choices["character"]) if "character" in choices else "",
                       perspective=perspective_label(choices["perspective"]) if "perspective" in choices else "",
                       intent=choices.get("listener_intent", ""))


def choose_from_mix_assist_menu(cache_path: str) -> str:
    """The context menu entry "AI Mix Assist...": returns the action picked, "" when cancelled."""
    meta = get_saved_mix_metadata(cache_path, load_mix_by_cache_path(cache_path))
    section = get_mix_assist_section(meta)
    intent = str(section.get("listener_intent") or section.get("intent") or "")
    entries = [
        (f"What this mix is about: {shorten(intent, 50) if intent else '<not worked out yet>'}", "mix_assist_edit_intent"),
        (f"Character: {mix_openness_label(mix_openness_index(meta))}", "mix_assist_openness"),
        (f"Intent: {perspective_label(mix_perspective_index(meta))}", "mix_assist_perspective"),
    ] + ([(f"Name: {mix_name(meta) or '<given at the first check>'}", "mix_assist_rename")]
         if mix_naming_enabled() and is_mix_saved(meta) else []) + [
        ("Check the mix now", "mix_assist_tidy_up"),
    ]
    if section.get("previous_tracks"):
        entries.append(("Undo the changes of the checks", "mix_assist_undo"))
    choice = xbmcgui.Dialog().select("Checks", [plain(label) for label, _action in entries])
    if choice is None or choice < 0 or choice >= len(entries):
        return ""
    return entries[choice][1]


def choose_mix_openness(cache_path: str) -> bool:
    meta = get_saved_mix_metadata(cache_path, load_mix_by_cache_path(cache_path))
    current = mix_openness_index(meta)
    choice = select_mix_openness("Character of this mix", current)
    if choice is None or choice == current:
        return False
    section = get_mix_assist_section(meta)
    if "perspective" not in section and "character" not in section and str(section.get("openness")) == str(CHECK_OFF):
        section["perspective"] = CHECK_OFF  # an older mix's Off was every check: Intent stays off
    section.pop("openness", None)
    section["character"] = choice
    meta[MIX_ASSIST_SECTION] = section
    save_json_file(mix_meta_path_from_cache_path(cache_path), meta)
    record_mix_history(cache_path, "assist_settings", openness=mix_openness_label(choice))
    return True


def choose_mix_perspective(cache_path: str) -> bool:
    meta = get_saved_mix_metadata(cache_path, load_mix_by_cache_path(cache_path))
    current = mix_perspective_index(meta)
    choice = select_perspective("Intent of this mix", current, default_mix_perspective())
    if choice is None or choice == current:
        return False
    section = get_mix_assist_section(meta)
    section["perspective"] = choice
    meta[MIX_ASSIST_SECTION] = section
    save_json_file(mix_meta_path_from_cache_path(cache_path), meta)
    record_mix_history(cache_path, "assist_settings", perspective=perspective_label(choice))
    return True


# --- Names: what a mix or station is about in a few words (by the AI at the first check, or by the listener) --

def mix_naming_enabled() -> bool:
    """Setting "Name mixes": the AI's short name instead of the seed song (stations: radio_naming_enabled)."""
    return get_setting_bool("mix_assist_name_mixes", True)


def own_mix_name(meta: dict) -> str:
    """The listener's name for the mix, given when saving or renaming it ("" without one). Older mixes kept a renamed
    mix's name in the AI Mix Assist section."""
    return str(meta.get("name") or get_mix_assist_section(meta).get("listener_name") or "").strip()


def mix_name(meta: dict) -> str:
    """The mix's name: the listener's, else the AI's (unless naming is switched off); "" without one. A mix that
    isn't saved yet shows no name: the AI's name comes with saving."""
    if not is_mix_saved(meta):
        return ""
    ai_name = str(get_mix_assist_section(meta).get("ai_name") or "").strip() if mix_naming_enabled() else ""
    return own_mix_name(meta) or ai_name


def rename_mix(cache_path: str) -> bool:
    """Your own name for the mix; an empty name goes back to the AI's."""
    meta = load_json_file(mix_meta_path_from_cache_path(cache_path))
    current = mix_name(get_saved_mix_metadata(cache_path, load_mix_by_cache_path(cache_path)))
    value = ask_text("Name of this mix", plain(current))
    if value is None:
        return False
    value = " ".join(value.split())
    if value == current or (not value and not own_mix_name(meta)):
        return False
    meta.pop("name", None)
    section = get_mix_assist_section(meta)
    if section.pop("listener_name", None) is not None:  # where older versions kept it
        meta[MIX_ASSIST_SECTION] = section
    if value:
        meta["name"] = value
    save_json_file(mix_meta_path_from_cache_path(cache_path), meta)
    record_mix_history(cache_path, "renamed", name=value)
    xbmc.executebuiltin("Container.Refresh")
    return True


def mix_assist_queue_path() -> str:
    return os.path.join(get_profile_dir(), "mixassist", "queue.json")


def queue_mix_assist_for_new_mix(cache_path: str, tracks: list[str]) -> None:
    """Ask the service to tidy up a mix that was just created (unless switched off, globally or for this mix).
    The AI Mix Assist choices made in the generate dialog are stored with the mix first."""
    apply_mix_assist_choices(cache_path, tracks)
    if not mix_assist_for_new_mixes() or len(tracks) < 2:
        return
    if mix_checks_off(get_saved_mix_metadata(cache_path, tracks)):
        log_ai(f"Checks: Character and Intent are off for {cache_path!r}; not queued.")
        return
    try:
        queue = [entry for entry in load_json_file(mix_assist_queue_path()).get("entries", [])
                 if entry.get("cache_path") != cache_path]
        queue.append({"cache_path": cache_path, "tracks": list(tracks), "queued_ts": int(time.time())})
        os.makedirs(os.path.dirname(mix_assist_queue_path()), exist_ok=True)
        save_json_file(mix_assist_queue_path(), {"entries": queue})
    except Exception as exc:
        log_ai(f"Checks: could not queue {cache_path!r}: {exc}", xbmc.LOGWARNING)


def pop_mix_assist_request() -> dict:
    """The oldest queued request, removed from the queue; {} if there is none."""
    path = mix_assist_queue_path()
    if not os.path.exists(path):
        return {}
    entries = load_json_file(path).get("entries", [])
    if not entries:
        return {}
    save_json_file(path, {"entries": entries[1:]})
    return entries[0]


def patch_playlist_for_mix(original: list[str], plan: dict) -> int:
    """Apply a plan to the music playlist if it still plays this mix. The playing track and the next one are
    never touched (Kodi may already be preparing the next file). Returns how many entries were changed."""
    try:
        items = execute_jsonrpc("Playlist.GetItems", {"playlistid": xbmc.PLAYLIST_MUSIC, "properties": ["file"]})
    except Exception:
        return 0
    files = [str(item.get("file") or "") for item in items.get("items") or []]
    if [canonical_audio_path(f) for f in files] != [canonical_audio_path(t) for t in original]:
        return 0
    playlist = get_music_playlist()
    protected = playlist.getposition() + 1
    replacements = {change["position"]: change["new"] for change in plan["changes"]}
    patched = 0
    for position in sorted(set(replacements) | set(plan["removed"]), reverse=True):
        index = position - 1
        if index <= protected:
            continue
        try:
            execute_jsonrpc("Playlist.Remove", {"playlistid": xbmc.PLAYLIST_MUSIC, "position": index})
            if position in replacements:
                track = replacements[position]
                metadata = collect_mix_track_metadata([track], allow_live_lookup=True)[0]  # label with the artist
                playlist.add(track, build_mix_playlist_item(track, metadata, position), index)
            patched += 1
        except Exception as exc:
            log_ai(f"Checks: could not patch playlist position {position}: {exc}", xbmc.LOGWARNING)
    return patched


def wait_until_kodi_has_loaded(timeout: float = 5.0) -> bool:
    """Wait (up to timeout seconds) while Kodi loads a list or shows its busy dialog: a redraw then would make Kodi
    drop that list while it is being filled (findings F14). False if it is still loading."""
    monitor = xbmc.Monitor()
    waited = 0.0
    while any(xbmc.getCondVisibility(condition) for condition in
              ("Container.IsUpdating", "Window.IsActive(busydialog)", "Window.IsActive(busydialognocancel)")):
        if waited >= timeout or monitor.waitForAbort(0.5):
            return False
        waited += 0.5
    return True


def process_mix_assist_request(entry: dict) -> None:
    """Tidy up a newly created mix in the background (run by the service), with a small progress bar."""
    cache_path = str(entry.get("cache_path") or "")
    original = [str(track) for track in entry.get("tracks") or []]
    if not cache_path or not original:
        return
    if load_mix_by_cache_path(cache_path) != original:
        log_ai(f"Checks: {cache_path!r} changed since it was queued; skipped.")
        return
    monitor = xbmc.Monitor()

    def check_abort() -> None:
        if monitor.abortRequested():
            raise MusicIPError("Kodi is shutting down.")

    try:
        with BackgroundProgress("Checking the new mix") as progress:
            plan = compute_mix_assist_plan(
                original, get_saved_mix_metadata(cache_path, original),
                progress=mix_assist_step_reporter(progress, MIX_ASSIST_STEPS, check=check_abort))
        check_abort()
        if load_mix_by_cache_path(cache_path) != original:
            log_ai(f"Checks: {cache_path!r} changed while it was checked; not applied.")
            return
        changed = record_mix_assist_result(cache_path, original, plan, automatic=True)
    except mix_assist_claude.ClaudeError as exc:
        report_automatic_mix_assist_error(exc)
        return
    except MusicIPError as exc:
        log_ai(f"Checks: {exc}", xbmc.LOGWARNING)
        return

    if not changed:
        return
    patched = patch_playlist_for_mix(original, plan)
    log_ai(f"Checks: {cache_path!r}: {len(plan['changes'])} replaced, {len(plan['removed'])} removed, "
             f"{patched} playlist entries patched.")
    if is_addon_mix_container_active() and wait_until_kodi_has_loaded():
        xbmc.executebuiltin("Container.Refresh")
    notify(mix_assist_result_message(plan))


# --- AI Mix Assist for Radio: the service checks a station's songs in a background thread ------------------
# A station starts with a plain mix, so it plays at once. Right away, its first songs and the largest
# mix for the picked song are held to the "More like this" rule for the picked song: what fits becomes the station's
# next songs, the rest leaves (2026-10-24; before, only songs that clearly didn't fit left, and the next song
# always stayed). Refills are seeded from the last song that passed a check (else the picked song) and checked
# before they are queued: against a profile that starts as the picked song and drifts with the station ("Station
# drift": how far), and by the AI against the song the refill is seeded from, or the picked song when the station
# stays close ("Station openness": how surprising each song may be).

# "Station drift": the profile has moved half the way to where the station went after this many songs.
RADIO_DRIFT_HALF_LIFE = (0, 60, 20)  # stay close to the picked song, drift slowly (~4 h), wander freely (~1 h 20)


def mix_assist_for_radio() -> bool:
    """Setting "Keep Radio on track", Character or Intent on, and the Claude CLI is there (without it, Radio works as
    before)."""
    return get_setting_bool("mix_assist_auto_radio", True) and station_checks_on() and mix_assist_available()


MIX_ASSIST_AVAILABLE = {"checked": 0.0, "found": False}


def mix_assist_available(max_age: float = 600) -> bool:
    """Whether the Claude CLI can be found; looked up at most every max_age seconds (the service asks often)."""
    now = time.monotonic()
    if not MIX_ASSIST_AVAILABLE["checked"] or now - MIX_ASSIST_AVAILABLE["checked"] > max_age:
        MIX_ASSIST_AVAILABLE.update(checked=now, found=bool(
            mix_assist_claude.find_cli(get_setting("mix_assist_cli_path", "").strip())))
    return MIX_ASSIST_AVAILABLE["found"]


def get_radio_drift_half_life(settings: dict | None = None) -> int:
    index = max(0, min(len(RADIO_DRIFT_HALF_LIFE) - 1, station_setting_index(settings, "drift")))
    return RADIO_DRIFT_HALF_LIFE[index]


def radio_check_progress(check=None):
    """mixassist progress for the service's background checks: no bar, but a chance to stop on Kodi's shutdown."""
    def report(*_args) -> None:
        if check:
            check()
    return report


# How many candidates a Radio check examines, in batches of 18, by Station openness (Focused ... Adventurous): a
# stricter station needs more to choose from (station #11, Focused: 5 of 36 fitted). And how many candidate lists
# it may draw them from: the first, then lists for the songs that passed (this check's newest first) or the
# station's earlier seeds, until enough songs fit (2026-10-24).
RADIO_CHECK_BATCHES = (6, 4, 2, 2, 2)
RADIO_CHECK_LISTS = 3
# A station that stays close to its picked song asks for a mix of that song again and again. Its mixes leave out
# the station's songs (played, queued, turned down) before the sound engine chooses, so each one brings the nearest
# songs the station hasn't had, at any variety; until 2026-11-01 such a station used at least variety 2, as the
# sound engine's mixes at 0 were its nearest songs in order, the same each time, and the station ran dry (roadmap
# I34).


def radio_mix_parameters(size: int, settings: dict | None = None, years: tuple | None = None) -> dict:
    """The parameters of a station's mixes: its variety and artist rule (a favourite's own, else Radio's); years: an
    Epoch station's time (station_years), the songs of other years left out."""
    params = {"size": max(1, int(size)), "variety": max(0, min(9, station_setting_index(settings, "variety"))),
              "rejectsize": max(0, min(20, station_setting_index(settings, "rejectsize")))}
    if years:
        params["years"] = (int(years[0]), int(years[1]))
    return params


def song_first_year(path: str) -> int:
    """A song's year as AI Mix Assist sees it (F51): its own, else the latest its compilation allows; 0 unknown."""
    try:
        item = resolve_units([path])[0]["item"]
    except Exception:
        return 0
    return int(item.get("year") or item.get("compilation_year") or 0)


def station_years(seed: str, settings: dict | None = None, intent: str = "") -> tuple | None:
    """The time an Epoch station's songs come from (concept_epoch.md): the span its intent states ("Years:
    1976-1979."), else the picked song's year +-2; None for the other perspectives or without a year."""
    if perspective_key(station_setting_index(settings, "perspective")) != "epoch" or not seed:
        return None
    seed_year = song_first_year(seed)
    span = mix_assist_checks.epoch_span(intent, seed_year)
    stated = mix_assist_checks.epoch_span(intent) is not None  # without a seed year: only a span the intent states
    log_radio(f"Radio mode: Epoch station, its songs from the years {span[0]}-{span[1]} "
              + ("(as its intent states)." if stated else f"(the picked song's year {seed_year} +-"
                 f"{mix_assist_checks.EPOCH_FALLBACK_YEARS}, until the intent states its time).")
              if span else "Radio mode: Epoch station, but the picked song has no year: songs of any time.")
    return span


def radio_check_batches(settings: dict | None = None) -> int:
    index = station_setting_index(settings, "openness")
    return RADIO_CHECK_BATCHES[2 if index == CHECK_OFF else max(0, min(len(RADIO_CHECK_BATCHES) - 1, index))]


def radio_more_candidates(seeds: list[str], seen, settings: dict | None = None, picked: str = "",
                          years: tuple | None = None):
    """more() for a Radio check: the next candidate list, from the songs chosen so far (the newest first), then from
    seeds, without the station's songs (seen: identities; the sound engine leaves them out before it chooses);
    [] when the lists are used up. A station that stays close asks about its picked song first, once more. years:
    an Epoch station's time."""
    used, seen = set(), set(seen)
    lists = {"left": RADIO_CHECK_LISTS - 1}
    again = [picked] if picked and get_radio_drift_half_life(settings) == 0 else []

    def more(chosen: list[str]) -> list[str]:
        while lists["left"] > 0:
            seed = again.pop() if again else next(
                (song for song in list(reversed(chosen)) + list(seeds) if normalize_track_identity(song) not in used), "")
            if not seed:
                return []
            used.add(normalize_track_identity(seed))
            try:
                mix = fetch_mix(seed, mix_assist.MUSICIP_MAX_MIX,
                                radio_mix_parameters(mix_assist.MUSICIP_MAX_MIX, settings, years), leave_out=seen)
            except MusicIPError as exc:
                log_radio(f"Radio mode: the mix for {seed!r} failed: {exc}", xbmc.LOGWARNING)
                continue
            lists["left"] -= 1
            fresh = [track for track in mix if normalize_track_identity(track) not in seen]
            if fresh:
                log_radio(f"Radio mode: the checks look further, in the mix for {seed!r}.")
                return fresh
        return []
    return more


def check_radio_start(tracks: list[str], count: int, check=None, settings: dict | None = None,
                      intent: str = "", years: tuple | None = None, checked=()) -> dict:
    """A new station's first check: "More like this" for the picked song (tracks[0]). The candidates are its first
    songs (tracks[1:], a plain mix), then the largest mix for it, then (if too few fit) the
    mixes for the songs that fit; up to count songs that fit are chosen, in that order. As check_radio_refill,
    plus the station's name (from the same AI call). intent: a favourite's saved description of the picked song,
    judged against instead of asking the AI again (it has its name too). years: an Epoch station's time. checked:
    the station's songs checked in advance (a favourite's openers): not judged again, and left out of the mix."""
    seed = tracks[0]
    tracks = list(tracks) + list(checked)  # for the leave-out and "seen" below; candidates are tracks[1:] only
    try:
        mix = fetch_mix(seed, mix_assist.MUSICIP_MAX_MIX,
                        radio_mix_parameters(mix_assist.MUSICIP_MAX_MIX, settings, years),
                        leave_out=[normalize_track_identity(track) for track in tracks])
    except MusicIPError as exc:
        log_radio(f"Radio mode: the mix for the start check failed: {exc}", xbmc.LOGWARNING)
        mix = []
    candidates, known = [], {normalize_track_identity(seed)} | {normalize_track_identity(track) for track in checked}
    for track in list(tracks[1:]) + mix:
        identity = normalize_track_identity(track)
        if identity not in known:
            known.add(identity)
            candidates.append(track)
    return check_radio_refill(seed, candidates, count, None, [seed], check=check, settings=settings, name=not intent,
                              seen=[normalize_track_identity(track) for track in tracks], intent=intent, years=years)


def station_intent_key(perspective: str, song: str) -> str:
    """Where a station keeps what its checks stated about a song: per perspective and song."""
    return f"{perspective}|{normalize_track_identity(song)}"


def check_radio_refill(reference_song: str, candidates: list[str], count: int, reference: dict | None,
                       neighbours: list[str], check=None, settings: dict | None = None, name: bool = False,
                       more_seeds: list[str] = (), seen=(), intent: str = "", years: tuple | None = None,
                       intents: dict | None = None) -> dict:
    """Choose a refill's songs from the candidates (in the mix's order): both signals must say they fit. Examines
    more the stricter the station (radio_check_batches); when the candidates run out first, further lists
    (radio_more_candidates: from the songs chosen, then more_seeds; without the station's songs, seen). Adds
    "reference": the station's profile after this refill (drifted towards the chosen songs), and "reference_song"
    and "perspective" (station_intent_key). intents: what the station's checks stated before, by station_intent_key;
    a refill from a song the station described before is judged against that description (roadmap I7)."""
    store = mix_assist_store()
    try:
        window = max(0, min(20, station_setting_index(settings, "rejectsize")))
        strictness, borderline = get_station_strictness(settings)
        perspective = perspective_key(station_setting_index(settings, "perspective"))
        if not intent and perspective is not None and intents:
            intent = str(intents.get(station_intent_key(perspective, reference_song)) or "")
            if intent:
                log_radio(f"Radio mode: the station described {reference_song!r} before ({perspective} perspective); "
                          f"the refill is judged against that description: {intent!r}")
        profile = "the station's drifting profile" if reference else "the song's own profile"
        log_radio(f"Radio mode: checking {len(candidates)} candidate(s) for {reference_song!r}: {count} wanted, "
                  f"Character {'off' if strictness is None else f'within {strictness}'}, Intent "
                  f"{'off' if perspective is None else perspective + (' (borderline accepted)' if borderline else '')}"
                  f", at most "
                  f"{radio_check_batches(settings)} batch(es), drift half-life {get_radio_drift_half_life(settings)} "
                  f"song(s), measured against {profile}, "
                  + (f"no artist repeat within {window} songs of the station's queue." if window
                     else "artists may repeat."))
        result = mix_assist.choose_additions(
            reference_song, candidates, count, store, mix_assist_ask(),
            resolve=lambda paths: resolve_units(paths),
            before=neighbours[len(neighbours) - window:] if window else [],
            scale_entries=character_reference(reference_song, store) if strictness is not None else (),
            strictness=strictness,
            artist_window=window,
            model=ai_model("rating"),
            progress=radio_check_progress(check),
            reference=reference,
            accept_borderline=borderline,
            name=name,
            max_batches=radio_check_batches(settings),
            more=radio_more_candidates(list(more_seeds), seen, settings,
                                       picked=reference_song if get_radio_drift_half_life(settings) == 0 else "",
                                       years=years),
            perspective=perspective,
            intent=intent,
        )
    finally:
        store.close()
    base = reference or result.get("seed_entry")
    result["reference"] = mix_assist.drift_reference(
        base, [result["entries"].get(path) for path in result["chosen"]], get_radio_drift_half_life(settings)) if base else None
    result["reference_song"], result["perspective"] = reference_song, perspective or ""  # the station keeps the intent
    return result


# --- Station information: what the radio station is, what it was about, how it drifted, what happened ------

RADIO_DRIFT_LABELS = ("Stay close to the picked song", "Drift slowly", "Wander freely")


def station_name(state: dict) -> str:
    """The station's name: a favourite's (with its number), else the AI's (from the check of its first songs); ""
    without one."""
    if not radio_naming_enabled() and not state.get("favourite_id"):
        return ""
    name = str(state.get("name") or "").strip()
    favourite = find_radio_favourite(favourite_id=str(state["favourite_id"])) if name and state.get("favourite_id") else None
    return favourite_title(dict(favourite, name=name)) if favourite else name


# --- Recent stations: the stations played lately, to pick up where the listener left off (roadmap I53) ----------
# Favourites and unsaved stations alike, the most recent first; how many: Settings > Radio > Stations > "Recent
# stations to keep" (0: none). Each station has an id of its own (recent_id), which it keeps when it is resumed. Its
# state is kept (a snapshot in the store, recent.py) when it starts, with every song it plays and when it ends,
# however it ends (Stop, Scan again, another station or mix, other media, Kodi's restart), with the point the playing
# song had reached (current_seconds, noted by the service's tick). Resuming it plays its playlist again from that
# song at that point, with what it had queued, the songs it has had (none repeats), what its checks turned down,
# its name, history and collages; its settings are followed as they are now (a favourite's own, as saved now). A
# favourite is listed once, with its latest session (played from the favourites, it starts fresh as before); an
# unsaved station saved as a favourite becomes that favourite in the list. Mixes are to follow on the same store (I54).

RECENT_RESUME_MIN_SECONDS = 10  # a song resumes at the point it had reached from this far in; before, from its start
RECENT_RESUME_END_SECONDS = 15  # this close to its end: the station resumes with the next song
RECENT_RESUME_SEEK_SECONDS = 20  # Kodi started the song from its beginning: the service seeks to the point until then
# What a snapshot leaves out: what belongs to the playback that ended, not to the station.
RECENT_TRANSIENT_FIELDS = ("ui_refresh_requested", "ui_refresh_ts", "not_playing_since", "next_refill_ts",
                           "resume_seconds", "resume_song", "scan_song", "tuning_started_ts")
# Why a station ended (stop_reason, or what replaced it), as the recent stations and the history say it.
RADIO_END_TEXTS = {
    "manual_stop": "Stop radio", "player_stop": "the player stopped", "scan_again": "Scan again",
    "replaced": "another station started", "external_playback": "other playback", "songs_added": "songs added to "
    "its playlist", "mix_started": "a mix started", "other_media": "other media", "startup_reset": "Kodi restarted",
    "playback_failed": "its playback failed",
}


def recent_stations_folder() -> str:
    return os.path.join(get_profile_dir(), "recent_stations")


def recent_stations_size() -> int:
    """Settings > Radio > Stations > "Recent stations to keep" (0 to recent_store.MAX_SIZE)."""
    return recent_store.clamp_size(get_setting_int("radio_recent_size", 10))


def new_recent_id() -> str:
    return f"s{int(time.time() * 1000)}{random.randrange(16 ** 4):04x}"


def format_song_time(seconds: object) -> str:
    """"2:31"."""
    seconds = max(0, int(seconds or 0))
    return f"{seconds // 60}:{seconds % 60:02d}"


def format_recent_when(ts: object) -> str:
    """"today 14:05", "yesterday 21:40", else "2026-12-03 18:12"."""
    try:
        moment = datetime.datetime.fromtimestamp(int(ts or 0))
    except (TypeError, ValueError, OverflowError, OSError):
        return ""
    if int(ts or 0) <= 0:
        return ""
    days = (datetime.date.fromtimestamp(time.time()) - moment.date()).days
    return {0: "today ", 1: "yesterday "}.get(days, moment.strftime("%Y-%m-%d ")) + moment.strftime("%H:%M")


def radio_end_text(reason: object) -> str:
    return RADIO_END_TEXTS.get(str(reason or ""), str(reason or "unknown"))


def recent_station_title(entry: dict) -> str:
    """A recent station's name: its favourite's title as it is now (with its number), else the station's name (the
    AI's, when stations are named), else its picked song."""
    favourite = find_radio_favourite(favourite_id=str(entry["favourite_id"])) if entry.get("favourite_id") else None
    if favourite:
        return favourite_title(favourite)
    name = str(entry.get("name") or "").strip() if radio_naming_enabled() else ""
    return name or str(entry.get("seed_label") or path_to_label(str(entry.get("seed") or "")))


def remember_station(state: dict, why: str, final: bool = False) -> bool:
    """Keep the playing (or just ending) station first among the recent stations, with a snapshot of its state. why:
    what happened (it started, a new song, it was saved, the reason it ended), for the log and the entry; final (it
    ends or is replaced): its collages are copied too, as the next station's replace them. A station without an id
    (started before there were recent stations) gets one; the caller saves the state. False when no station is kept
    (none are, by the setting) or this one has nothing to resume; it never stops the radio."""
    queue = song_entries(state.get("queue"))
    size = recent_stations_size()
    if not queue or not state.get("seed") or size <= 0:
        return False
    if not recent_store.valid_id(state.get("recent_id")):
        state["recent_id"] = new_recent_id()
    entry_id = str(state["recent_id"])
    folder = recent_stations_folder()
    try:
        earlier = recent_store.find(folder, entry_id) or {}
        favourite_id = str(state.get("favourite_id") or "")
        picked = next((str(event.get("seed") or "") for event in state.get("events") or []
                       if isinstance(event, dict) and event.get("kind") == "started"), "")
        position = max(0, min(len(queue) - 1, int(state.get("current_position") or 0)))
        entry = {
            "id": entry_id,
            "favourite_id": favourite_id,
            "name": str(state.get("name") or ""),
            "seed": str(state["seed"]),
            "seed_label": picked or str(earlier.get("seed_label") or path_to_label(str(state["seed"]))),
            "current_song": str(state.get("current_song") or queue[position]["file"]),
            "current_label": str(state.get("current_label") or queue[position].get("label") or ""),
            "current_seconds": max(0, int(state.get("current_seconds") or 0)),
            "position": position,
            "queued": len(queue),
            "played": int(state.get("played") or 0),
            "first_ts": int(earlier.get("first_ts") or state.get("playing_started_ts") or time.time()),
            "last_ts": int(time.time()),
            "ended": why if final else "",
            "cover": str(earlier.get("cover") or ""),
            "fanart": str(earlier.get("fanart") or ""),
        }
        pictures = {}
        if final:
            pictures = recent_store.keep_pictures(folder, entry_id, str(state.get("station_cover") or ""),
                                                  str(state.get("station_fanart") or ""))
            for path in (entry["cover"], entry["fanart"]):
                if path and path not in pictures.values() and pictures:
                    forget_cached_image(path)
            entry.update(pictures)
        snapshot = {key: value for key, value in state.items() if key not in RECENT_TRANSIENT_FIELDS}
        left = recent_store.remember(folder, entry, snapshot, size,
                                     replaces=lambda other: bool(favourite_id) and other.get("favourite_id") == favourite_id)
    except (OSError, ValueError) as exc:
        log_radio(f"Recent stations: could not keep the station {entry_id!r} ({why}): {exc}", xbmc.LOGWARNING)
        return False
    log_radio(f"Recent stations: {'updated' if earlier else 'added'} {recent_station_title(entry)!r} ({entry_id}"
              + (f", favourite {favourite_id}" if favourite_id else ", not saved") + f"; {why}"
              + (", it ends" if final else "") + f"): at {entry['current_label']!r} ({format_song_time(entry['current_seconds'])} "
              f"in), position {position} of {len(queue)} in its playlist; {entry['played']} played, "
              f"{len(state.get('seen') or [])} seen, {len(state.get('rejected') or [])} turned down, "
              f"{len(state.get('events') or [])} history event(s)"
              + (f"; its pictures kept: {sorted(kind for kind, path in pictures.items() if path)}" if pictures else
                 "; no pictures to keep yet" if final else "")
              + f"; {len(recent_store.entries(folder))} of {size} kept.")
    for other in left:
        reason = ("an earlier session of the same favourite" if favourite_id and other.get("favourite_id") == favourite_id
                  else f"more than {size} kept")
        log_radio(f"Recent stations: {recent_station_title(other)!r} ({other['id']}) left the list: {reason}.")
        forget_recent_pictures(other)
    return True


def remember_playing_station(why: str) -> None:
    """The playing station's state is about to be replaced or end: keep it among the recent stations first."""
    if radio_phase() != "playing":
        return
    state = get_radio_state()
    had_id = bool(state.get("recent_id"))
    if remember_station(state, why, final=True) and not had_id:
        save_radio_state(state)


def forget_recent_pictures(entry: dict) -> None:
    for path in (entry.get("cover"), entry.get("fanart")):
        if path:
            forget_cached_image(str(path))


def load_recent_stations() -> list[dict]:
    """The recent stations, the most recent first; beyond the setting's number (it was lowered) they leave."""
    folder = recent_stations_folder()
    size = recent_stations_size()
    try:
        left = recent_store.trim(folder, size)
    except OSError as exc:
        log_radio(f"Recent stations: could not shorten the list to {size}: {exc}", xbmc.LOGWARNING)
        left = []
    for other in left:
        log_radio(f"Recent stations: {recent_station_title(other)!r} ({other['id']}) left the list: the setting keeps "
                  f"{size} now.")
        forget_recent_pictures(other)
    return recent_store.entries(folder)


def add_recent_stations_folder() -> None:
    count = len(load_recent_stations())
    if not count:
        return
    label = f"Recent stations ({count})"
    item = xbmcgui.ListItem(label=label, offscreen=True)
    apply_music_metadata(item, label)
    set_item_icon(item, SKIN_FOLDER_ICON)
    if RADIO_SCREEN_ART.get("fanart"):  # on the Radio screen: its background, like its other entries
        item.setArt({"fanart": RADIO_SCREEN_ART["fanart"]})
    set_station_info_action(item)
    add_directory_item(HANDLE, addon_url(action="radio_recent"), item, isFolder=True)


def playing_recent_id() -> str:
    return str(get_radio_state().get("recent_id") or "") if radio_phase() == "playing" else ""


def recent_station_artwork(entry: dict) -> dict:
    """A favourite's artwork as it is now, else the pictures kept with the entry."""
    favourite = find_radio_favourite(favourite_id=str(entry["favourite_id"])) if entry.get("favourite_id") else None
    if favourite:
        paths = {"thumb": favourite_artwork(favourite, "cover"), "fanart": favourite_artwork(favourite, "fanart")}
    else:
        paths = {"thumb": str(entry.get("cover") or ""), "fanart": str(entry.get("fanart") or "")}
    return {key: path for key, path in paths.items() if path and os.path.isfile(path)}


def show_recent_stations() -> None:
    """The recent stations, the most recent first: a click resumes one where it left off; the playing one opens its
    information."""
    xbmcplugin.setPluginCategory(HANDLE, "Recent stations")
    xbmcplugin.setContent(HANDLE, "files")
    keep_second_lines()
    playing = playing_recent_id()
    for entry in load_recent_stations():
        label = plain(recent_station_title(entry))
        item = xbmcgui.ListItem(label=label, offscreen=True)
        apply_music_metadata(item, label)
        now_playing = entry["id"] == playing
        set_item_icon(item, media_icon(PLAYING_ICON if now_playing else "radio"))
        artwork = recent_station_artwork(entry)
        if artwork:
            item.setArt(artwork)
        song = str(entry.get("current_label") or "")
        if now_playing:
            second = f"Playing now: {song}"
        else:
            second = f"Left off at {song} ({format_song_time(entry.get('current_seconds'))})"
            when = format_recent_when(entry.get("last_ts"))
            second += f" | {when}" if when else ""
        set_second_line(item, plain(second))
        item.setProperty("IsPlayable", "false")
        info = {"action": "radio_info"} if now_playing else {"action": "radio_recent_info", "id": entry["id"]}
        item.setProperty("MusicIP.InfoAction", addon_url(**info))
        url = addon_url(**info) if now_playing else addon_url(action="radio_resume_recent", id=entry["id"],
                                                               nonce=new_nonce())
        favourite = find_radio_favourite(favourite_id=str(entry["favourite_id"])) if entry.get("favourite_id") else None
        item.addContextMenuItems(station_context_menu(
            playing=now_playing, favourite=favourite, recent=entry, info=info,
            remove=("Remove from recent stations",
                    run_plugin_url(action="radio_remove_recent", id=entry["id"], nonce=new_nonce()))))
        add_directory_item(HANDLE, url, item, isFolder=False)
    end_directory(HANDLE, cacheToDisc=False)


def show_recent_station_info(entry_id: str) -> None:
    """A recent station's information as it left off (the playing one's is the station's own)."""
    if playing_recent_id() == entry_id:
        show_radio_info()
        return
    folder = recent_stations_folder()
    entry = recent_store.find(folder, entry_id)
    snapshot = recent_store.snapshot(folder, entry_id) if entry else {}
    if not entry or not snapshot.get("seed"):
        notify("This station is no longer in the list.", xbmcgui.NOTIFICATION_WARNING)
        return
    state = dict(snapshot, phase="off", stopped_ts=int(entry.get("last_ts") or snapshot.get("stopped_ts") or 0),
                 stop_reason=str(entry.get("ended") or snapshot.get("stop_reason") or ""),
                 current_label=str(entry.get("current_label") or snapshot.get("current_label") or ""),
                 current_seconds=int(entry.get("current_seconds") or 0))
    if entry.get("favourite_id"):
        favourite = find_radio_favourite(favourite_id=str(entry["favourite_id"]))
        state["name"] = str(favourite.get("name") or "") if favourite else ""
    title = recent_station_title(entry)
    show_info_window(title, radio_facts(state), radio_info_tabs(state),
                     lambda: show_info_pages(title, radio_info_pages(state)))


def resume_recent_station(entry_id: str) -> None:
    """Pick up a recent station where it left off (reopen_radio_station)."""
    folder = recent_stations_folder()
    entry = recent_store.find(folder, entry_id)
    snapshot = recent_store.snapshot(folder, entry_id) if entry else {}
    if not entry or not song_entries(snapshot.get("queue")) or not snapshot.get("seed"):
        log_radio(f"Recent stations: {entry_id!r} can't be resumed: "
                  + ("not in the list" if not entry else "its snapshot is missing or empty") + ".", xbmc.LOGWARNING)
        notify("This station can no longer be resumed.", xbmcgui.NOTIFICATION_WARNING)
        return
    title = recent_station_title(entry)
    if playing_recent_id() == entry_id:
        notify(plain(f"Already playing: {title}"))
        replace_with_radio_mode_menu()
        return
    with BackgroundProgress(plain(f"Resuming {title}...")) as progress:
        resumed = reopen_radio_station(entry, snapshot, progress)
    if resumed:
        replace_with_radio_mode_menu()


def resume_point(queue: list[dict], position: int, seconds: int, metadata_list: list[dict]) -> tuple[int, int, str]:
    """Where a resumed station begins: (playlist position, seconds into that song, why, for the log)."""
    if seconds < RECENT_RESUME_MIN_SECONDS:
        return position, 0, f"from the start of the song it was playing ({seconds} s in)"
    duration = parse_duration_seconds((metadata_list[position] if position < len(metadata_list) else {}).get("duration"))
    if duration and seconds > duration - RECENT_RESUME_END_SECONDS:
        if position + 1 < len(queue):
            return position + 1, 0, (f"with the next song: the one it was playing was {duration - seconds} s from its "
                                     f"end")
        return position, 0, f"from the start of its last queued song ({duration - seconds} s from its end)"
    return position, seconds, f"at {format_song_time(seconds)} into the song it was playing"


def reopen_radio_station(entry: dict, snapshot: dict, progress) -> bool:
    """Play a recent station again from where it left off: its playlist (the songs it had queued and the last ones
    it played), from the song it was playing at the point it had reached, with the rest of its state. The playing
    station, if any, is kept among the recent stations first. False on failure."""
    entry_id = str(entry["id"])
    queue = song_entries(snapshot.get("queue"))
    files = [str(song["file"]) for song in queue]
    position = max(0, min(len(queue) - 1, int(snapshot.get("current_position") or 0)))
    playing_song = str(snapshot.get("current_song") or "")
    if playing_song and files[position] != playing_song and playing_song in files:
        position = files.index(playing_song)
    progress(30, "Looking up the songs")
    metadata_list = collect_mix_track_metadata(files, allow_live_lookup=True, include_player_metadata=False)
    position, seconds, how = resume_point(queue, position, int(snapshot.get("current_seconds") or 0), metadata_list)

    favourite_id = str(snapshot.get("favourite_id") or "")
    favourite = find_radio_favourite(favourite_id=favourite_id) if favourite_id else None
    end_discovery_for_station()
    remember_playing_station("replaced")
    now = int(time.time())
    started_ts = int(get_radio_state().get("started_ts") or 0) if radio_phase() != "off" else 0
    state = {key: value for key, value in snapshot.items() if key not in RECENT_TRANSIENT_FIELDS}
    state.pop("stopped_ts", None)
    left_ts = int(snapshot.get("stopped_ts") or entry.get("last_ts") or 0)
    left_why = str(entry.get("ended") or snapshot.get("stop_reason") or "")
    state.update({
        "recent_id": entry_id,
        "phase": "playing",
        "started_ts": started_ts or now,
        "playing_started_ts": now,  # a new playback: a check still running for its earlier one is dropped
        "stop_reason": "",
        "queue": queue,
        "current_position": position,
        "current_song": files[position],
        "current_label": str(queue[position].get("label") or path_to_label(files[position])),
        "current_seconds": seconds,
        "resume_seconds": seconds,  # the service seeks there if Kodi starts the song from its beginning
        "resume_song": files[position] if seconds else "",
        "ui_refresh_requested": True,
    })
    if favourite:  # as the favourite is now: renamed, or its own settings changed meanwhile
        state.update(favourite_id=favourite_id, name=favourite.get("name", ""), settings=favourite_settings(favourite))
    elif favourite_id:
        state["favourite_id"] = ""
    events = [event for event in state.get("events") or [] if isinstance(event, dict)]
    events.append({"kind": "resumed", "ts": now, "song": state["current_label"], "seconds": seconds,
                   "left_ts": left_ts, "left_why": left_why})
    state["events"] = events[-200:]
    save_radio_state(state)

    progress(90, "Starting playback")
    try:
        play_tracks_as_music_playlist(files, metadata_list, numbered=False, station=True, start=position, offset=seconds)
        enqueue_metadata_refresh_for_tracks(files, metadata_list=metadata_list, reason_context="radio")
    except Exception as exc:
        state.update({"phase": "off", "stopped_ts": int(time.time()), "stop_reason": "playback_failed"})
        save_radio_state(state)
        notify(f"Radio could not resume: {exc}", xbmcgui.NOTIFICATION_ERROR)
        log_radio(f"Recent stations: resuming {entry_id!r} failed: {exc}", xbmc.LOGERROR)
        return False

    title = recent_station_title(dict(entry, favourite_id=state.get("favourite_id", "")))
    log_radio(f"Recent stations: resumed {title!r} ({entry_id}) {how}: {state['current_label']!r}, position "
              f"{position} of {len(queue)} queued ({len(queue) - position - 1} to come), {state.get('played', 0)} "
              f"played so far, {len(state.get('seen') or [])} seen, {len(state.get('rejected') or [])} turned down; it "
              f"had stopped {format_sidecar_ts(left_ts)} ({radio_end_text(left_why)})"
              + (f"; favourite {favourite_id}, with its settings as saved now" if favourite else
                 f"; its favourite {favourite_id} was removed meanwhile, so it plays as an unsaved station" if favourite_id
                 else "; not saved as a favourite") + ".", xbmc.LOGINFO)
    remember_station(state, "resumed")
    notify(plain(f"Resuming {title}."))
    return True


def restart_recent_station(entry_id: str) -> None:
    """Start a recent station afresh from its picked song: a favourite as from the favourites, else a new station."""
    entry = recent_store.find(recent_stations_folder(), entry_id)
    if not entry:
        notify("This station is no longer in the list.", xbmcgui.NOTIFICATION_WARNING)
        return
    favourite = find_radio_favourite(favourite_id=str(entry["favourite_id"])) if entry.get("favourite_id") else None
    log_radio(f"Recent stations: {recent_station_title(entry)!r} ({entry_id}) starts afresh from its picked song "
              f"{entry.get('seed_label')!r}" + (f" as favourite {favourite['id']}." if favourite else "."))
    if favourite:
        play_radio_favourite(str(favourite["id"]))
    elif start_radio_station(str(entry.get("seed") or "")):
        replace_with_radio_mode_menu()


def remove_recent_station(entry_id: str) -> None:
    entry = recent_store.find(recent_stations_folder(), entry_id)
    if not entry:
        xbmc.executebuiltin("Container.Refresh")
        return
    note = " The favourite station stays." if entry.get("favourite_id") else ""
    if not xbmcgui.Dialog().yesno("Recent stations", plain(
            f"Remove \"{recent_station_title(entry)}\" from the recent stations? It can't be resumed then.{note}")):
        return
    removed = recent_store.remove(recent_stations_folder(), entry_id)
    if removed:
        forget_recent_pictures(removed)
        log_radio(f"Recent stations: {recent_station_title(removed)!r} ({entry_id}) removed by the listener.")
    xbmc.executebuiltin("Container.Refresh")


# --- Recent mixes: the mixes played lately, to pick up where the listener left off (roadmap I54) ----------------
# As the recent stations, on the same store (recent.py): saved mixes and the unsaved current mix alike, the most
# recent first; how many: Settings > Mixing > "Recent mixes to keep" (0: none). A mix has no state of its own that
# plays, so the service follows the playback (service.run_recent_mix_tick): when the playing song changes, it asks
# which mix plays (match_playing_mix), and keeps that mix (remember_mix) with the song and the point it has reached
# (noted every RECENT_MIX_NOTE_SECONDS too); when the mix stops or other playback replaces it, it keeps it once
# more, as it ended. One entry per mix file (its id comes from the file), so an unsaved mix saved later is the saved
# mix in the list. Its snapshot holds its songs and sidecar, as an unsaved mix is deleted when the next new mix
# replaces it (and at Kodi's start): resuming one that is gone restores it as the current mix, not saved. Resuming
# plays the mix as it is now (a saved mix may have been tidied up meanwhile) from the song it was playing (by file,
# else by position) at the point it had reached.

RECENT_MIX_NOTE_SECONDS = 30  # a playing mix's point is noted this often (a crash loses no more)
# Why a mix stopped playing, as the recent mixes say it.
MIX_END_TEXTS = {
    "player_stop": "the player stopped", "replaced": "another mix played", "other_playback": "other playback",
    "radio": "the radio started", "discovery": "Discovery mode started", "other_media": "other media",
    "kodi_exit": "Kodi was closed",
}


def recent_mixes_folder() -> str:
    return os.path.join(get_profile_dir(), "recent_mixes")


def recent_mixes_size() -> int:
    """Settings > Mixing > "Recent mixes to keep" (0 to recent_store.MAX_SIZE)."""
    return recent_store.clamp_size(get_setting_int("mix_recent_size", 10))


def recent_mix_resume_path() -> str:
    """A resumed mix's point, for the service to seek to if Kodi starts the song from its beginning."""
    return os.path.join(get_profile_dir(), "recent_mix_resume.json")


def recent_mix_id(cache_path: str) -> str:
    return "m" + hashlib.sha1(canonical_audio_path(cache_path).encode("utf-8")).hexdigest()[:20]


def mix_end_text(reason: object) -> str:
    return MIX_END_TEXTS.get(str(reason or ""), str(reason or "unknown"))


def mix_song_position(tracks: list[str], song: str, fallback: object = 0) -> int:
    """The song's place in the mix (by file; also a mix listing's plugin://...play_track entry), else fallback (a
    song since taken out of the mix)."""
    wanted = playlist_track_identity(song)
    for index, track in enumerate(tracks):
        if canonical_audio_path(track) == wanted:
            return index
    try:
        return max(0, min(len(tracks) - 1, int(fallback or 0)))
    except (TypeError, ValueError):
        return 0


def mix_track_label_from_meta(meta: dict, path: str) -> str:
    """"Artist - Title" from a sidecar's recorded metadata (it holds it even when the mix's files are gone), else
    from the library (radio_seed_label), else the file name."""
    snapshots = meta.get("track_metadata_by_path") if isinstance(meta, dict) else None
    snapshot = snapshots.get(canonical_audio_path(path)) if isinstance(snapshots, dict) else None
    title = str(snapshot.get("title") or "").strip() if isinstance(snapshot, dict) else ""
    artist = snapshot.get("artist") if isinstance(snapshot, dict) else ""
    artist = ", ".join(artist) if isinstance(artist, list) else str(artist or "").strip()
    return f"{artist} - {title}" if title and artist else radio_seed_label(path)


def recent_mix_info(entry: dict) -> tuple[str, bool, bool]:
    """(its name, saved, its files exist) as the mix is now; from the entry when its files are gone."""
    cache_path = str(entry.get("cache_path") or "")
    if cache_path and xbmcvfs.exists(cache_path):
        try:
            meta = get_saved_mix_metadata(cache_path)
            return saved_mix_name(meta), is_mix_saved(load_json_file(mix_meta_path_from_cache_path(cache_path))), True
        except Exception:
            pass
    return str(entry.get("name") or path_to_label(str(entry.get("seed") or ""))), bool(entry.get("saved")), False


def remember_mix(cache_path: str, song: str, seconds: int, why: str, final: bool = False) -> bool:
    """Keep the playing (or just stopped) mix first among the recent mixes: where it is (song, point), with a
    snapshot of its songs and sidecar while its files exist, and copies of its collages when they changed. why: what
    happened (a new song, it was resumed, why it stopped), for the log and the entry; final: it stopped. A mix whose
    files are gone (an unsaved mix replaced by a new one) keeps its last snapshot. False when none are kept."""
    size = recent_mixes_size()
    if not cache_path or size <= 0:
        return False
    folder = recent_mixes_folder()
    entry_id = recent_mix_id(cache_path)
    try:
        earlier = recent_store.find(folder, entry_id) or {}
        exists = bool(xbmcvfs.exists(cache_path))
        if exists:
            tracks = load_mix_by_cache_path(cache_path)
            meta = load_json_file(mix_meta_path_from_cache_path(cache_path))
            name = saved_mix_name(get_saved_mix_metadata(cache_path, tracks))
        elif earlier:
            kept = recent_store.snapshot(folder, entry_id)
            tracks = [str(track) for track in kept.get("tracks") or [] if track]
            meta = kept.get("meta") if isinstance(kept.get("meta"), dict) else {}
            name = str(earlier.get("name") or "")
        else:
            log_mixing(f"Recent mixes: {cache_path!r} ({why}) is gone and was never kept; nothing to keep.")
            return False
        if not tracks:
            return False
        song = str(song or earlier.get("current_song") or tracks[0])
        position = mix_song_position(tracks, song, earlier.get("position"))
        if playlist_track_identity(tracks[position]) == playlist_track_identity(song):
            song = tracks[position]  # the mix's own spelling of it (not a listing's plugin:// entry)
        entry = {
            "id": entry_id,
            "cache_path": cache_path,
            "seed": str(meta.get("seed") or tracks[0]),
            "name": name,
            "saved": is_mix_saved(meta),
            "current_song": song,
            "current_label": mix_track_label_from_meta(meta, song),
            "current_seconds": max(0, int(seconds or 0)),
            "position": position,
            "tracks": len(tracks),
            "first_ts": int(earlier.get("first_ts") or time.time()),
            "last_ts": int(time.time()),
            "ended": why if final else "",
            "cover": str(earlier.get("cover") or ""),
            "fanart": str(earlier.get("fanart") or ""),
            "picture_source": str(earlier.get("picture_source") or ""),
        }
        pictures = {}
        if exists:
            cover, fanart = (existing_mix_collage(cache_path, tracks, kind) for kind in ("cover", "fanart"))
            source = f"{cover}|{fanart}"
            if (cover or fanart) and source != entry["picture_source"]:
                pictures = recent_store.keep_pictures(folder, entry_id, cover, fanart)
                for path in (entry["cover"], entry["fanart"]):
                    if path and pictures and path not in pictures.values():
                        forget_cached_image(path)
                entry.update(pictures, picture_source=source)
        snapshot = {"cache_path": cache_path, "tracks": tracks, "meta": meta} if exists else None
        left = recent_store.remember(folder, entry, snapshot, size)
    except (OSError, ValueError, MusicIPError) as exc:
        log_mixing(f"Recent mixes: could not keep {cache_path!r} ({why}): {exc}", xbmc.LOGWARNING)
        return False
    log_mixing(f"Recent mixes: {'updated' if earlier else 'added'} {name!r} ({entry_id}, "
               f"{'saved' if entry['saved'] else 'not saved'}, {os.path.basename(cache_path)}; {why}"
               + (", it stopped" if final else "") + f"): at {entry['current_label']!r} "
               f"({format_song_time(entry['current_seconds'])} in), song {position + 1} of {len(tracks)}"
               + ("" if exists else "; its files are gone, its last snapshot stays")
               + (f"; its collages kept: {sorted(kind for kind, path in pictures.items() if path)}" if pictures else "")
               + f"; {len(recent_store.entries(folder))} of {size} kept.")
    for other in left:
        log_mixing(f"Recent mixes: {other.get('name')!r} ({other['id']}) left the list: more than {size} kept.")
        forget_recent_pictures(other)
    return True


def note_mix_point(cache_path: str, song: str, seconds: int) -> None:
    """The point a playing mix's song has reached, noted in its entry (the service, every RECENT_MIX_NOTE_SECONDS)."""
    folder = recent_mixes_folder()
    entry_id = recent_mix_id(cache_path)
    entry = recent_store.find(folder, entry_id)
    if entry and playlist_track_identity(str(entry.get("current_song") or "")) == playlist_track_identity(song):
        recent_store.update(folder, entry_id, current_seconds=max(0, int(seconds or 0)), last_ts=int(time.time()))


def load_recent_mixes() -> list[dict]:
    """The recent mixes, the most recent first; beyond the setting's number (it was lowered) they leave."""
    folder = recent_mixes_folder()
    size = recent_mixes_size()
    try:
        left = recent_store.trim(folder, size)
    except OSError as exc:
        log_mixing(f"Recent mixes: could not shorten the list to {size}: {exc}", xbmc.LOGWARNING)
        left = []
    for other in left:
        log_mixing(f"Recent mixes: {other.get('name')!r} ({other['id']}) left the list: the setting keeps {size} now.")
        forget_recent_pictures(other)
    return recent_store.entries(folder)


def add_recent_mixes_folder(fanart: str = "") -> None:
    count = len(load_recent_mixes())
    if not count:
        return
    label = f"Recent mixes ({count})"
    item = xbmcgui.ListItem(label=label, offscreen=True)
    apply_music_metadata(item, label)
    set_item_icon(item, SKIN_FOLDER_ICON)
    if fanart:  # while Discovery plays: its background, like the screen's other entries
        item.setArt({"fanart": fanart})
    add_directory_item(HANDLE, addon_url(action="mix_recent"), item, isFolder=True)


def recent_mix_artwork(entry: dict) -> dict:
    """The mix's collages as they are now, else the copies kept with the entry."""
    cache_path = str(entry.get("cache_path") or "")
    paths = {}
    if cache_path and xbmcvfs.exists(cache_path):
        try:
            tracks = load_mix_by_cache_path(cache_path)
            paths = {"thumb": existing_mix_collage(cache_path, tracks, "cover"),
                     "fanart": existing_mix_collage(cache_path, tracks, "fanart")}
        except Exception:
            paths = {}
    for key, kind in (("thumb", "cover"), ("fanart", "fanart")):
        paths[key] = paths.get(key) or str(entry.get(kind) or "")
    return {key: path for key, path in paths.items() if path and os.path.isfile(path)}


def show_recent_mixes() -> None:
    """The recent mixes, the most recent first: a click resumes one where it left off; the playing one opens."""
    xbmcplugin.setPluginCategory(HANDLE, "Recent mixes")
    xbmcplugin.setContent(HANDLE, "files")
    keep_second_lines()
    playing = playing_mix_cache_path()
    playing_id = recent_mix_id(playing) if playing else ""
    for entry in load_recent_mixes():
        name, saved, exists = recent_mix_info(entry)
        label = plain(name)
        item = xbmcgui.ListItem(label=label, offscreen=True)
        apply_music_metadata(item, label)
        now_playing = entry["id"] == playing_id
        set_item_icon(item, media_icon(PLAYING_ICON) if now_playing else CURRENT_MIX_ICON)
        artwork = recent_mix_artwork(entry)
        if artwork:
            item.setArt(artwork)
        song = str(entry.get("current_label") or "")
        if now_playing:
            second = f"Playing now: {song}"
        else:
            second = f"Left off at {song} ({format_song_time(entry.get('current_seconds'))})"
            when = format_recent_when(entry.get("last_ts"))
            second += f" | {when}" if when else ""
        set_second_line(item, plain(second + ("" if saved else " | not saved")))
        item.setProperty("IsPlayable", "false")
        cache_path = str(entry.get("cache_path") or "")
        if now_playing:
            url, folder = build_saved_browse_url(cache_path), True
        else:
            url, folder = addon_url(action="mix_resume_recent", id=entry["id"], nonce=new_nonce()), False
        if exists:
            item.setProperty("MusicIP.InfoAction", addon_url(action="mix_info", cache_path=cache_path))
        item.addContextMenuItems(mix_context_menu(
            cache_path, playing=now_playing, recent=entry, open_mix=not now_playing,
            remove=("Remove from recent mixes",
                    run_plugin_url(action="mix_remove_recent", id=entry["id"], nonce=new_nonce()))))
        add_directory_item(HANDLE, url, item, isFolder=folder)
    end_directory(HANDLE, cacheToDisc=False)


def restore_recent_mix(cache_path: str, snapshot: dict) -> list[str]:
    """Write a mix whose files are gone back from its snapshot, as the current mix, not saved (it was an unsaved mix
    a new one replaced, or a mix deleted since: it becomes a saved mix again only when the listener saves it).
    Returns its songs."""
    tracks = [str(track) for track in snapshot.get("tracks") or [] if track]
    meta = dict(snapshot.get("meta") if isinstance(snapshot.get("meta"), dict) else {}, unsaved=True)
    meta.setdefault("seed", tracks[0])
    meta.setdefault("track_count", len(tracks))
    previous = get_current_mix_cache_path()
    handle = xbmcvfs.File(cache_path, "w")
    try:
        handle.write("\n".join(tracks))
    finally:
        handle.close()
    save_json_file(mix_meta_path_from_cache_path(cache_path), meta)
    save_json_file(current_mix_state_path(), {"cache_path": cache_path, "refresh_token": ""})
    if previous and previous != cache_path and not is_mix_saved(load_json_file(mix_meta_path_from_cache_path(previous))):
        delete_saved_mix_files(previous)  # as a new mix replaces it
        log_mixing(f"Recent mixes: the unsaved current mix {os.path.basename(previous)!r} was replaced by the restored "
                   f"one and deleted.")
    record_mix_history(cache_path, "restored")
    return tracks


def resume_recent_mix(entry_id: str, from_start: bool = False) -> None:
    """Pick up a recent mix where it left off: the mix as it is now (restored first when its files are gone) from
    the song it was playing, at the point it had reached. from_start: from its first song ("Play" of
    a mix whose files are gone: it is restored all the same)."""
    folder = recent_mixes_folder()
    entry = recent_store.find(folder, entry_id)
    snapshot = recent_store.snapshot(folder, entry_id) if entry else {}
    cache_path = str((entry or {}).get("cache_path") or "")
    exists = bool(cache_path) and bool(xbmcvfs.exists(cache_path))
    if not entry or not cache_path or (not exists and not snapshot.get("tracks")):
        log_mixing(f"Recent mixes: {entry_id!r} can't be resumed: "
                   + ("not in the list" if not entry else "its files and its snapshot are gone") + ".", xbmc.LOGWARNING)
        notify("This mix can no longer be resumed.", xbmcgui.NOTIFICATION_WARNING)
        return
    name, _saved, _exists = recent_mix_info(entry)
    if cache_path == playing_mix_cache_path():
        notify(plain(f"Already playing: {name}"))
        return
    try:
        tracks = load_mix_by_cache_path(cache_path) if exists else restore_recent_mix(cache_path, snapshot)
    except Exception as exc:
        notify(f"The mix could not be resumed: {exc}", xbmcgui.NOTIFICATION_ERROR)
        log_mixing(f"Recent mixes: resuming {entry_id!r} failed: {exc}", xbmc.LOGERROR)
        return
    position = 0 if from_start else mix_song_position(tracks, str(entry.get("current_song") or ""), entry.get("position"))
    moved = not from_start and canonical_audio_path(tracks[position]) != canonical_audio_path(str(entry.get("current_song") or ""))
    metadata_list = collect_mix_track_metadata(tracks, allow_live_lookup=True, include_player_metadata=False)
    seconds = 0 if moved or from_start else int(entry.get("current_seconds") or 0)
    position, seconds, how = resume_point([{"file": track} for track in tracks], position, seconds, metadata_list)
    if from_start:
        how = "from its first song, as asked"
    if moved:
        how = (f"with the song now at its place {position + 1}: the one it was playing "
               f"({entry.get('current_label')!r}) is no longer in the mix")
    end_discovery_for_station("mix_started")
    try:
        if seconds:
            save_json_file(recent_mix_resume_path(), {"song": tracks[position], "seconds": seconds,
                                                      "ts": int(time.time())})
        play_tracks_as_music_playlist(tracks, metadata_list, start=position, offset=seconds)
        enqueue_metadata_refresh_for_tracks(tracks, cache_path=cache_path, metadata_list=metadata_list,
                                            reason_context="resume_recent_mix")
    except Exception as exc:
        notify(f"The mix could not be resumed: {exc}", xbmcgui.NOTIFICATION_ERROR)
        log_mixing(f"Recent mixes: playing {entry_id!r} failed: {exc}", xbmc.LOGERROR)
        return
    label = mix_track_label_from_meta(load_json_file(mix_meta_path_from_cache_path(cache_path)), tracks[position])
    if not from_start:  # played from the start, it is played as from its listing (restored, if so, is recorded)
        record_mix_history(cache_path, "resumed", song=label, seconds=seconds,
                           left_ts=int(entry.get("last_ts") or 0), left_why=str(entry.get("ended") or ""))
    log_mixing(f"Recent mixes: {'played' if from_start else 'resumed'} {name!r} ({entry_id}, {os.path.basename(cache_path)}"
               + ("" if exists else ", restored from its snapshot as the current mix, not saved")
               + f") {how}: {label!r}, song {position + 1} of {len(tracks)}; it had stopped "
               f"{format_sidecar_ts(entry.get('last_ts'))} ({mix_end_text(entry.get('ended'))}).", xbmc.LOGINFO)
    remember_mix(cache_path, tracks[position], seconds, "played from the start" if from_start else "resumed")
    notify(plain(f"{'Playing' if from_start else 'Resuming'} {name}."))
    try:
        xbmc.executebuiltin(f"Container.Update({build_saved_browse_url(cache_path)},replace)")
    except Exception as exc:
        log_mixing(f"Recent mixes: could not show the resumed mix: {exc}", xbmc.LOGWARNING)


def play_mix_from_start(cache_path: str) -> None:
    """ "Play" of a mix (saved, current or recent): the whole mix from its first song, then its
    listing, as after a new mix. The playing mix isn't started again."""
    if not cache_path or not xbmcvfs.exists(cache_path):
        notify("This mix no longer exists.", xbmcgui.NOTIFICATION_WARNING)
        return
    tracks = load_mix_by_cache_path(cache_path)
    name = mix_name(get_saved_mix_metadata(cache_path, tracks)) or os.path.basename(cache_path)
    if not tracks:
        notify(plain(f"{name} has no songs."), xbmcgui.NOTIFICATION_WARNING)
        return
    if canonical_audio_path(cache_path) == canonical_audio_path(playing_mix_cache_path() or ""):
        notify(plain(f"Already playing: {name}"))
        return
    metadata_list = collect_mix_track_metadata(tracks, allow_live_lookup=True, include_player_metadata=False)
    end_discovery_for_station("mix_started")
    try:
        play_tracks_as_music_playlist(tracks, metadata_list)
        enqueue_metadata_refresh_for_tracks(tracks, cache_path=cache_path, metadata_list=metadata_list,
                                            reason_context="play_mix")
    except Exception as exc:
        notify(f"The mix could not be played: {exc}", xbmcgui.NOTIFICATION_ERROR)
        log_mixing(f"Play mix: {os.path.basename(cache_path)!r} failed: {exc}", xbmc.LOGERROR)
        return
    log_mixing(f"Play mix: {name!r} ({os.path.basename(cache_path)}), {len(tracks)} song(s), from "
               f"{mix_track_label_from_meta(load_json_file(mix_meta_path_from_cache_path(cache_path)), tracks[0])!r}; "
               f"the service keeps it among the recent mixes as it plays.", xbmc.LOGINFO)
    notify(plain(f"Playing {name}."))
    try:
        xbmc.executebuiltin(f"Container.Update({build_saved_browse_url(cache_path)},replace)")
    except Exception as exc:
        log_mixing(f"Play mix: could not show the mix: {exc}", xbmc.LOGWARNING)


def take_mix_resume_point() -> dict:
    """The point a resumed mix's song should begin at ({"song", "seconds", "ts"}), once: the file is removed."""
    path = recent_mix_resume_path()
    point = load_json_file(path)
    if point:
        try:
            os.remove(path)
        except OSError:
            pass
    return point


def remove_recent_mix(entry_id: str) -> None:
    entry = recent_store.find(recent_mixes_folder(), entry_id)
    if not entry:
        xbmc.executebuiltin("Container.Refresh")
        return
    name, saved, exists = recent_mix_info(entry)
    note = " The saved mix stays." if saved and exists else \
        " It isn't saved and its files are gone, so it is gone for good." if not exists else ""
    if not xbmcgui.Dialog().yesno("Recent mixes", plain(
            f"Remove \"{name}\" from the recent mixes? It can't be resumed then.{note}")):
        return
    removed = recent_store.remove(recent_mixes_folder(), entry_id)
    if removed:
        forget_recent_pictures(removed)
        log_mixing(f"Recent mixes: {removed.get('name')!r} ({entry_id}) removed by the listener.")
    xbmc.executebuiltin("Container.Refresh")


# --- Favourite stations: a station's picked song and name, kept to play again; it always starts fresh -----------
# Each has a number: it stays with the station, comes before its name and is drawn into its artwork. Numbers only
# go up and are never given twice, not even a removed station's (radio_favourites.json keeps the highest given).
# The artwork is kept twice, without the number too ("cover_plain", "fanart_plain"), so a changed look of the number
# (FAVOURITE_NUMBER_*) is drawn anew on the next load.

FAVOURITE_NUMBER_HEIGHT = 0.2    # of the artwork's height
FAVOURITE_NUMBER_OPACITY = 0.6   # white, see-through
FAVOURITE_NUMBER_MARGIN = 0.05   # of the artwork's height, from the lower right corner


def radio_favourites_path() -> str:
    return os.path.join(get_profile_dir(), "radio_favourites.json")


def load_radio_favourites() -> list[dict]:
    """The favourite stations; those without a number yet (saved before favourites had numbers) get one."""
    stations = load_json_file(radio_favourites_path()).get("stations")
    stations = [station for station in stations or [] if isinstance(station, dict) and station.get("seed")]
    if number_radio_favourites(stations):
        save_radio_favourites(stations)
    return stations


def highest_favourite_number(stations: list[dict]) -> int:
    """The highest number a favourite has ever had, removed ones included."""
    stored = load_json_file(radio_favourites_path())
    given = stored.get("last_number")
    numbers = [station.get("number") for station in list(stations) + list(stored.get("stations") or [])
               if isinstance(station, dict)]  # the stored ones too: a removal saves the list without its station
    return max([0] + [number for number in [given] + numbers if isinstance(number, int)])


def next_favourite_number(stations: list[dict]) -> int:
    """The number for a new favourite: one more than any favourite has ever had."""
    return highest_favourite_number(stations) + 1


def number_radio_favourites(stations: list[dict]) -> bool:
    """Numbers for the favourites without one, in the order they were saved, and into artwork without its number
    or with a number drawn differently. Returns whether anything changed."""
    changed = False
    for station in sorted((entry for entry in stations if not isinstance(entry.get("number"), int)),
                          key=lambda entry: int(entry.get("saved_ts") or 0)):
        station["number"] = next_favourite_number(stations)
        changed = True
    for station in stations:
        sources, numbered = {}, True
        for kind in ("cover", "fanart"):
            current, original = favourite_artwork(station, kind), favourite_artwork(station, f"{kind}_plain")
            if current and original == plain_favourite_artwork_path(current):  # drawn here: its original
                sources[kind] = original
            elif current and not station.get("artwork_number"):  # without a number: saved before favourites had
                # numbers, or by a service still running older code (numbered artwork without its original, from
                # the first numbered version, keeps its number as it is)
                sources[kind], numbered = current, False
        if sources and (not numbered or station.get("artwork_mark") != favourite_number_mark(station["number"])):
            if keep_favourite_artwork(station, sources.get("cover", ""), sources.get("fanart", "")):
                changed = True
    return changed


def plain_favourite_artwork_path(path: str) -> str:
    """The original (without the number) kept with a favourite's numbered picture."""
    folder, name = os.path.split(path)
    base, fanart = (name[:-len("_fanart.jpg")], True) if name.endswith("_fanart.jpg") else (name[:-len(".jpg")], False)
    return os.path.join(folder, f"{base}_plain{'_fanart' if fanart else ''}.jpg")


def favourite_number_mark(number: int) -> str:
    """The number and how it is drawn, kept with the artwork: when either changes, the number is drawn anew."""
    return f"{number}|{FAVOURITE_NUMBER_HEIGHT}|{FAVOURITE_NUMBER_OPACITY}|{FAVOURITE_NUMBER_MARGIN}"


def favourite_title(station: dict) -> str:
    """"3. Night Drive": a favourite's number and name."""
    name = str(station.get("name") or station.get("seed_label") or path_to_label(str(station.get("seed") or "")))
    return f"{station['number']}. {name}" if isinstance(station.get("number"), int) else name


def save_radio_favourites(stations: list[dict]) -> None:
    save_json_file(radio_favourites_path(), {"stations": stations, "last_number": highest_favourite_number(stations)})


def find_radio_favourite(favourite_id: str = "", seed: str = "") -> dict | None:
    for station in load_radio_favourites():
        if favourite_id and station.get("id") == favourite_id:
            return station
        if seed and canonical_audio_path(str(station.get("seed"))) == canonical_audio_path(seed):
            return station
    return None


def add_radio_favourites_folder() -> None:
    count = len(load_radio_favourites())
    if not count:
        return
    label = f"Favourite stations ({count})"
    item = xbmcgui.ListItem(label=label, offscreen=True)
    apply_music_metadata(item, label)
    set_item_icon(item, SKIN_FOLDER_ICON)  # a folder of stations, like Recent mixes
    if RADIO_SCREEN_ART.get("fanart"):  # on the Radio screen: its background, like its other entries
        item.setArt({"fanart": RADIO_SCREEN_ART["fanart"]})
    add_directory_item(HANDLE, addon_url(action="radio_favourites"), item, isFolder=True)


def save_favourite_artwork(favourite_id: str, cover: str, fanart: str) -> bool:
    """Keep a station's most recent collages as the favourite's artwork. Returns whether it was saved."""
    stations = load_radio_favourites()
    station = next((entry for entry in stations if entry.get("id") == favourite_id), None)
    if not station or not keep_favourite_artwork(station, cover, fanart):
        return False
    save_radio_favourites(stations)
    return True


def keep_favourite_artwork(station: dict, cover: str, fanart: str) -> bool:
    """Copies of the pictures as the favourite's artwork, with its number, and without it (a new file each time:
    Kodi caches pictures by path); its earlier ones are removed. Updates station; returns whether anything was
    kept."""
    favourite_id = str(station.get("id") or "")
    folder = os.path.join(get_profile_dir(), "covers")
    os.makedirs(folder, exist_ok=True)
    stamp = int(time.time() * 1000)
    while any(os.path.exists(os.path.join(folder, f"favourite_{favourite_id}_{stamp}{suffix}.jpg"))
              for suffix in ("", "_fanart", "_plain", "_plain_fanart")):
        stamp += 1  # a new name every time
    kept = {}
    for kind, source in (("cover", cover), ("fanart", fanart)):
        if source and os.path.isfile(source):
            suffix = "" if kind == "cover" else "_fanart"
            target = os.path.join(folder, f"favourite_{favourite_id}_{stamp}{suffix}.jpg")
            plain_copy = plain_favourite_artwork_path(target)
            shutil.copyfile(source, plain_copy)
            shutil.copyfile(source, target)
            if isinstance(station.get("number"), int):
                draw_favourite_number(target, station["number"])
            kept.update({kind: target, f"{kind}_plain": plain_copy})
    if not kept:
        return False
    earlier = [str(station.get(key) or "") for kind in ("cover", "fanart") if kind not in kept
               for key in (kind, f"{kind}_plain")]  # a kind not drawn this time keeps its earlier picture (F56)
    remove_favourite_artwork(favourite_id, keep=list(kept.values()) + [path for path in earlier if path])
    station.pop("artwork_number", None)  # before the look of the number was kept with it
    station.update(kept, artwork_mark=favourite_number_mark(station["number"]) if isinstance(station.get("number"), int) else "")
    return True


def draw_favourite_number(path: str, number: int) -> bool:
    """The favourite's number in the lower right corner of a picture: its digits FAVOURITE_NUMBER_HEIGHT of the
    picture's height, white at FAVOURITE_NUMBER_OPACITY. False without Pillow, the font or a readable picture."""
    font_path = chart_font_path()
    try:
        from PIL import Image, ImageDraw, ImageFont
        image = Image.open(path).convert("RGBA")
    except Exception:
        return False
    if not font_path:
        return False
    text = str(number)

    def ink(font):  # where the digits' ink is, drawn at (0, 0): measured, as Kodi's Pillow 6 has no getbbox
        mask = Image.new("L", (font.size * (len(text) + 1), font.size * 2), 0)
        ImageDraw.Draw(mask).text((0, 0), text, font=font, fill=255)
        return mask.getbbox() or (0, 0, 1, 1)

    height = image.height * FAVOURITE_NUMBER_HEIGHT
    left, top, right, bottom = ink(ImageFont.truetype(font_path, 100))
    font = ImageFont.truetype(font_path, max(1, round(100 * height / max(1, bottom - top))))  # the digits' height
    left, top, right, bottom = ink(font)
    margin = round(image.height * FAVOURITE_NUMBER_MARGIN)
    layer = Image.new("RGBA", image.size, (0, 0, 0, 0))
    ImageDraw.Draw(layer).text((image.width - margin - right, image.height - margin - bottom), text, font=font,
                               fill=(255, 255, 255, round(255 * FAVOURITE_NUMBER_OPACITY)))
    Image.alpha_composite(image, layer).convert("RGB").save(path, "JPEG", quality=88)
    return True


def remove_favourite_artwork(favourite_id: str, keep: list[str] = ()) -> None:
    folder = os.path.join(get_profile_dir(), "covers")
    pattern = re.compile(rf"favourite_{re.escape(favourite_id)}_\d+(_plain)?(_fanart)?\.jpg")
    for name in os.listdir(folder) if os.path.isdir(folder) else []:
        path = os.path.join(folder, name)
        if pattern.fullmatch(name) and path not in keep:
            try:
                os.remove(path)
            except OSError:
                continue
            forget_cached_image(path)


def favourite_artwork(favourite: dict, kind: str) -> str:
    path = str((favourite or {}).get(kind) or "")
    return path if path and os.path.isfile(path) else ""


def save_station_as_favourite() -> None:
    state = get_radio_state()
    seed = str(state.get("seed") or "")
    if radio_phase() != "playing" or not seed:
        notify("No station is playing.", xbmcgui.NOTIFICATION_WARNING)
        return
    existing = find_radio_favourite(seed=seed)
    if existing:
        notify(plain(f"Already a favourite: {favourite_title(existing)}"))
        return
    favourite = add_favourite_from_state(state, str(state.get("station_cover") or ""),
                                         str(state.get("station_fanart") or ""))
    state.update(favourite_id=favourite["id"], name=favourite["name"], settings=favourite_settings(favourite),
                 ui_refresh_requested=True)
    remember_station(state, "saved as a favourite")  # its recent entry becomes the favourite
    save_radio_state(state)
    notify(plain(f"Saved as favourite station: {favourite_title(favourite)}"))
    replace_with_radio_mode_menu()


def save_recent_station_as_favourite(entry_id: str) -> None:
    """A recent station that doesn't play, saved as a favourite from its last state (as "Save as favourite station"
    saves a playing one): its entry becomes the favourite's, where it is in the list."""
    folder = recent_stations_folder()
    entry = recent_store.find(folder, entry_id)
    state = recent_store.snapshot(folder, entry_id) if entry else {}
    seed = str(state.get("seed") or "")
    if not entry or not seed:
        notify("This station is no longer in the list.", xbmcgui.NOTIFICATION_WARNING)
        return
    if playing_recent_id() == entry_id:
        save_station_as_favourite()
        return
    existing = find_radio_favourite(seed=seed)
    if existing:
        notify(plain(f"Already a favourite: {favourite_title(existing)}"))
        return
    favourite = add_favourite_from_state(state, str(entry.get("cover") or ""), str(entry.get("fanart") or ""))
    state.update(favourite_id=favourite["id"], name=favourite["name"], settings=favourite_settings(favourite))
    try:
        recent_store.write_json(recent_store.snapshot_path(folder, entry_id), state)
        recent_store.update(folder, entry_id, favourite_id=favourite["id"], name=favourite["name"])
    except OSError as exc:
        log_radio(f"Recent stations: could not mark {entry_id!r} as favourite {favourite['id']}: {exc}", xbmc.LOGWARNING)
    log_radio(f"Recent stations: {entry.get('seed_label')!r} ({entry_id}) saved as favourite {favourite['id']} "
              f"{favourite_title(favourite)!r} from the recent stations, with its settings as it left off; its entry is "
              f"the favourite's now.", xbmc.LOGINFO)
    notify(plain(f"Saved as favourite station: {favourite_title(favourite)}"))
    xbmc.executebuiltin("Container.Refresh")


def add_favourite_from_state(state: dict, cover: str, fanart: str) -> dict:
    """A new favourite from a station's state (playing, or as a recent station left off), with the pictures as its
    artwork. Returns it."""
    seed = str(state.get("seed") or "")
    picked = next((event.get("seed") for event in state.get("events") or [] if event.get("kind") == "started"), "")
    settings = state.get("settings") if isinstance(state.get("settings"), dict) else {}
    opener = state.get("opener") if isinstance(state.get("opener"), dict) and state["opener"].get("file") else None
    stations = load_radio_favourites()
    favourite = {
        "id": new_nonce(),
        "number": next_favourite_number(stations),
        "openness": station_setting_index(settings, "openness"),
        "drift": station_setting_index(settings, "drift"),
        "perspective": station_setting_index(settings, "perspective"),
        "variety": station_setting_index(settings, "variety"),
        "rejectsize": station_setting_index(settings, "rejectsize"),
        "borderline": station_accepts_borderline(settings),
        "vary_opener": station_opener_level(settings),  # Radio's value now: the favourite keeps it
        "name": station_name(state) or picked or path_to_label(seed),
        "seed": seed,
        "seed_label": picked or path_to_label(seed),
        "intent": str(state.get("intent") or ""),
        "saved_ts": int(time.time()),
        # The song this session opened with: the favourite's first start leaves it out (RECENT_OPENERS).
        **({"recent_openers": [opener]} if opener else {}),
    }
    save_radio_favourites(stations + [favourite])
    save_favourite_artwork(favourite["id"], cover, fanart)
    return find_radio_favourite(favourite_id=favourite["id"]) or favourite


def show_radio_favourites() -> None:
    """The favourite stations by number: a click starts one fresh from its picked song; the playing one opens its
    information, as everywhere."""
    xbmcplugin.setPluginCategory(HANDLE, "Favourite stations")
    xbmcplugin.setContent(HANDLE, "files")
    keep_second_lines()
    state = get_radio_state() if radio_phase() == "playing" else {}
    playing_id = str(state.get("favourite_id") or "")
    for station in sorted(load_radio_favourites(), key=lambda entry: entry["number"]):
        label = plain(favourite_title(station))
        item = xbmcgui.ListItem(label=label, offscreen=True)
        apply_music_metadata(item, label)
        now_playing = station["id"] == playing_id
        set_item_icon(item, media_icon(PLAYING_ICON if now_playing else "radio"))
        artwork = {key: path for key, path in (("thumb", favourite_artwork(station, "cover")),
                                                 ("fanart", favourite_artwork(station, "fanart"))) if path}
        if artwork:  # its most recent collage
            item.setArt(artwork)
        openness, drift = favourite_setting_labels(station)
        second = f"{station.get('seed_label') or ''} | {openness} | {drift}"
        if now_playing:
            second = f"Playing now: {state.get('current_label') or ''} | {openness} | {drift}"
        set_second_line(item, plain(second))
        item.setProperty("IsPlayable", "false")
        info = {"action": "radio_info"} if now_playing else {"action": "radio_favourite_info", "id": station["id"]}
        item.addContextMenuItems(station_context_menu(
            playing=now_playing, favourite=station, recent=recent_favourite_entry(str(station["id"])), info=info,
            remove=("Remove from favourite stations",
                    run_plugin_url(action="radio_remove_favourite", id=station["id"], nonce=new_nonce()))))
        item.setProperty("MusicIP.InfoAction", addon_url(**info))
        url = addon_url(**info) if now_playing else addon_url(action="radio_play_favourite", id=station["id"],
                                                               nonce=new_nonce())
        add_directory_item(HANDLE, url, item, isFolder=False)
    end_directory(HANDLE, cacheToDisc=False)


def show_radio_favourite_info(favourite_id: str) -> None:
    """A favourite station's information: what it starts from, its settings, what it is about."""
    station = find_radio_favourite(favourite_id=favourite_id)
    if not station:
        notify("This favourite station no longer exists.", xbmcgui.NOTIFICATION_WARNING)
        return
    name = favourite_title(station)
    picked = str(station.get("seed_label") or path_to_label(str(station["seed"])))
    openness, drift = favourite_setting_labels(station)
    overview = "\n".join([
        f"Picked song: {picked}{album_suffix(station.get('seed'))}",
        f"Variety: {station_setting_index(favourite_settings(station), 'variety')}",
        f"Artists: {artist_rule_label(station_setting_index(favourite_settings(station), 'rejectsize'))}",
        f"Character: {openness}",
        f"Drift: {drift}",
        f"Intent: {favourite_perspective_label(station)}"
        + (", borderline accepted" if station_accepts_borderline(favourite_settings(station)) else ""),
        f"Vary first song: {opener_level_text(favourite_settings(station))}",
        f"Saved: {format_sidecar_ts(station.get('saved_ts'))}",
        "",
        "A favourite always starts fresh from its picked song; its name, settings and what it is about stay.",
        f"{OPENER_DESCRIPTIONS[station_opener_level(favourite_settings(station))]}: each start chooses "
        f"{station_opener_count(favourite_settings(station))} songs for the next one and checks them against what the "
        f"picked song is about (the picked song itself opens them when it didn't open one of the last "
        f"{RECENT_OPENERS} starts); the next start opens with them, so no song plays unchecked."
        if station_varies_opener(favourite_settings(station))
        else "It always opens with its picked song (\"Vary first song\" is Off).",
    ] + favourite_opener_lines(station))
    about = str(station.get("intent") or "").strip() or \
        "Not described yet. The AI describes a station when it checks its first songs."
    tabs = [{"title": "Overview", "text": overview, "image": favourite_artwork(station, "fanart")},
            {"title": "What it is about", "text": about}]
    show_info_window(name, f"Favourite station | {openness} | {drift}", tabs,
                     lambda: show_info_pages(name, [(tab["title"], plain(tab["text"])) for tab in tabs]))


FAVOURITE_SETTINGS = ("variety", "rejectsize", "openness", "drift", "perspective", "borderline", "vary_opener")
FAVOURITE_FLAGS = ("borderline",)  # on or off; the others are numbers

# "Vary first song" (roadmap I49): Off, Narrow or Broad. A favourite played from its list opens with the songs its
# previous start chose and checked in advance, OPENER_COUNTS of them; the choice leaves out what its last
# RECENT_OPENERS starts opened with. A favourite saved before 2026-11-29 has true (Narrow) or false (Off).
OPENER_LEVELS = ("Off", "Narrow", "Broad")
OPENER_DESCRIPTIONS = ("Always opens with its picked song",
                       "Opens with a short run of songs close to its picked song",
                       "Opens with a longer run of songs close to its picked song, and they repeat less often")
OPENER_COUNTS = (0, 2, 5)
MAX_OPENERS = max(OPENER_COUNTS)
RECENT_OPENERS = 3


def same_track(first: str, second: str) -> bool:
    return normalize_track_identity(str(first or "")) == normalize_track_identity(str(second or ""))


def song_entries(entries) -> list[dict]:
    return [entry for entry in entries if isinstance(entry, dict) and entry.get("file")] \
        if isinstance(entries, list) else []


def recent_openers_size(favourite: dict | None) -> int:
    """How many songs a favourite remembers as its recent openers: its last RECENT_OPENERS starts' worth (Narrow's
    when it is Off, for the picked songs it opened with)."""
    return RECENT_OPENERS * max(OPENER_COUNTS[1], station_opener_count(favourite_settings(favourite)))


def recent_openers(favourite: dict | None) -> list[dict]:
    """The songs a favourite's last RECENT_OPENERS starts opened with, {"file", "label"}, the latest last."""
    return song_entries((favourite or {}).get("recent_openers"))[-recent_openers_size(favourite):]


def opener_label(entry: dict) -> str:
    return str(entry.get("label") or path_to_label(str(entry.get("file") or "")))


def note_start_openers(favourite_id: str, opened: list[dict], used_advance: bool = False) -> list[dict]:
    """Note the songs a favourite's start opened with as its latest openers (recent_openers); used_advance: they
    were the songs chosen in advance, which are used up then. Returns its recent openers."""
    stations = load_radio_favourites()
    station = next((entry for entry in stations if entry.get("id") == favourite_id), None)
    if not station:
        return []
    earlier = [entry for entry in recent_openers(station)
               if not any(same_track(entry["file"], song["file"]) for song in opened)]
    station["recent_openers"] = (earlier + list(opened))[-recent_openers_size(station):]
    if used_advance:
        for key in ("next_openers", "next_openers_key", "next_openers_ts"):
            station.pop(key, None)
    save_radio_favourites(stations)
    return station["recent_openers"]


def next_openers_key(favourite: dict | None) -> dict:
    """What the songs chosen in advance for a favourite's next start were judged with: when one of these changed
    since, they are not used (they might not fit now)."""
    settings = favourite_settings(favourite)
    intent = favourite_intent(favourite)
    return {"openness": station_setting_index(settings, "openness"),
            "perspective": station_setting_index(settings, "perspective"),
            "borderline": station_accepts_borderline(settings),
            "intent": hashlib.sha1(intent.encode("utf-8")).hexdigest()[:12] if intent else ""}


NEXT_OPENERS_KEY_LABELS = {"openness": "Character", "perspective": "Intent", "borderline": "accept borderline",
                           "intent": "the saved description"}


def next_openers(favourite: dict | None) -> tuple[list[dict], str]:
    """The songs a favourite's previous start chose and checked in advance for its next start ({"file", "label"});
    when there are none to use, why not. As many as its "Vary first song" asks for now (songs chosen for Narrow
    open a Broad start too, before Broad chooses its own)."""
    count = station_opener_count(favourite_settings(favourite))
    if not count:
        return [], "\"Vary first song\" is off"
    entries = song_entries((favourite or {}).get("next_openers"))[:count]
    if not entries:
        return [], "no songs chosen in advance yet: a start chooses them once its first songs are checked"
    made, now = (favourite or {}).get("next_openers_key") or {}, next_openers_key(favourite)
    changed = [NEXT_OPENERS_KEY_LABELS[key] for key in now if made.get(key) != now[key]]
    if changed:
        return [], f"the songs chosen in advance were judged with another {', '.join(changed)}"
    return entries, ""


def save_next_openers(favourite_id: str, entries: list[dict], key: dict) -> bool:
    """Keep the songs a start chose and checked for the favourite's next start (the service, after its check)."""
    stations = load_radio_favourites()
    station = next((entry for entry in stations if entry.get("id") == favourite_id), None)
    if not station:
        return False
    station.update(next_openers=list(entries)[:MAX_OPENERS], next_openers_key=dict(key),
                   next_openers_ts=int(time.time()))
    save_radio_favourites(stations)
    return True


def check_radio_openers(seed: str, count: int, size: int, check=None, settings: dict | None = None, intent: str = "",
                        years: tuple | None = None, leave_out=(), with_picked: bool = False) -> dict:
    """The songs for a favourite's next start: the picked song's mix without leave_out (the songs this start had,
    and its recent openers), judged against the picked song's description and profile as the start check judges
    (check_radio_refill); up to count are chosen. with_picked: the picked song is the first of them (it fits by
    definition, unjudged), the others are judged."""
    if with_picked:
        if count <= 1:
            return {"chosen": [seed], "not_fitting": [], "checked": True, "picked": True}
        result = check_radio_openers(seed, count - 1, size, check=check, settings=settings, intent=intent, years=years,
                                     leave_out=leave_out)
        return dict(result, chosen=[seed] + list(result.get("chosen") or []), picked=True)
    try:
        candidates = fetch_mix(seed, size, radio_mix_parameters(size, settings, years), leave_out=list(leave_out))
    except MusicIPError as exc:
        log_radio(f"Radio mode: the mix for the songs of the next start failed: {exc}", xbmc.LOGWARNING)
        return {"chosen": [], "not_fitting": [], "checked": False}
    candidates = [track for track in candidates if not same_track(track, seed)]
    return check_radio_refill(seed, candidates, count, None, [seed], check=check, settings=settings,
                              seen=list(leave_out), intent=intent, years=years)


def favourite_settings(favourite: dict | None) -> dict:
    """A favourite's own station settings: what it was saved with (older favourites have fewer or none: Radio's
    settings apply to the rest)."""
    favourite = favourite or {}
    own = {key: favourite[key] for key in FAVOURITE_SETTINGS if key not in FAVOURITE_FLAGS
           and isinstance(favourite.get(key), int) and not isinstance(favourite.get(key), bool)}
    own.update({key: favourite[key] for key in FAVOURITE_FLAGS if isinstance(favourite.get(key), bool)})
    level = favourite.get("vary_opener")  # 0..2; true (Narrow) or false (Off) when saved before 2026-11-29
    if isinstance(level, int) and 0 <= int(level) < len(OPENER_LEVELS):
        own["vary_opener"] = int(level)
    return own


def station_opener_level(settings: dict | None = None) -> int:
    """Radio > Stations > "Vary a favourite's first song" (a favourite's own, if it has one): 0 Off, 1 Narrow,
    2 Broad (OPENER_LEVELS). Radio's setting was on or off before 2026-11-29: on is Narrow."""
    if isinstance(settings, dict) and isinstance(settings.get("vary_opener"), int):
        return max(0, min(len(OPENER_LEVELS) - 1, int(settings["vary_opener"])))
    raw = str(get_setting("radio_vary_opener", "1") or "").strip().lower()
    level = {"true": 1, "false": 0}.get(raw)
    if level is None:
        try:
            level = int(raw)
        except ValueError:
            level = 1
    return max(0, min(len(OPENER_LEVELS) - 1, level))


def station_opener_count(settings: dict | None = None) -> int:
    """How many songs a favourite played from its list opens with, chosen and checked in advance (0: Off)."""
    return OPENER_COUNTS[station_opener_level(settings)]


def station_varies_opener(settings: dict | None = None) -> bool:
    """A favourite played from its list opens with songs its previous start chose and checked in advance
    (next_openers): "Vary first song" is Narrow or Broad."""
    return station_opener_count(settings) > 0


def opener_level_text(settings: dict | None) -> str:
    """"Narrow (2 songs chosen in advance)", for a favourite's information and the log."""
    level = station_opener_level(settings)
    return OPENER_LEVELS[level] + (f" ({OPENER_COUNTS[level]} songs chosen in advance)" if OPENER_COUNTS[level] else "")


def favourite_flag(settings: dict | None, key: str) -> bool:
    return station_accepts_borderline(settings)


def artist_rule_label(window: int) -> str:
    return f"no repeat within {window} songs" if window else "may repeat"


def favourite_opener_lines(station: dict) -> list[str]:
    """What a favourite's next start opens with, and what its last starts opened with (its information)."""
    lines = []
    if station_varies_opener(favourite_settings(station)):
        openers, why = next_openers(station)
        lines.append(f"Next start opens with: {', '.join(opener_label(entry) for entry in openers)} (chosen "
                     f"{format_sidecar_ts(station.get('next_openers_ts'))})" if openers
                     else f"Next start opens with its picked song: {why}.")
    recent = recent_openers(station)
    if recent:
        lines.append(f"Opened recently with (the latest last): {', '.join(opener_label(entry) for entry in recent)}")
    return lines


def favourite_setting_lines(station: dict) -> list[tuple[str, str]]:
    """(line, key) for each of a favourite's settings, as its "Station settings..." list shows them."""
    settings = favourite_settings(station)
    openness, drift = favourite_setting_labels(station)
    return [(f"Variety: {station_setting_index(settings, 'variety')}", "variety"),
            (f"Artists: {artist_rule_label(station_setting_index(settings, 'rejectsize'))}", "rejectsize"),
            (f"Character: {openness}", "openness"),
            (f"Drift: {drift}", "drift"),
            (f"Intent: {favourite_perspective_label(station)}", "perspective"),
            (f"Accept borderline: {'on' if station_accepts_borderline(settings) else 'off'}", "borderline"),
            (f"Vary first song: {OPENER_LEVELS[station_opener_level(settings)]}", "vary_opener")]


def choose_favourite_setting(favourite_id: str) -> None:
    """The context menu entry "Station settings...": the favourite's settings, one to change."""
    station = find_radio_favourite(favourite_id=favourite_id)
    if not station:
        return
    lines = favourite_setting_lines(station)
    choice = xbmcgui.Dialog().select(f"Settings of {plain(favourite_title(station))}", [plain(line) for line, _ in lines])
    if choice is None or choice < 0 or choice >= len(lines):
        return
    change_favourite_setting(favourite_id, lines[choice][1])


def favourite_setting_labels(favourite: dict) -> tuple[str, str]:
    settings = favourite_settings(favourite)
    openness = mix_openness_label(station_setting_index(settings, "openness"))
    drift = RADIO_DRIFT_LABELS[max(0, min(2, station_setting_index(settings, "drift")))]
    return openness, drift


def favourite_intent(favourite: dict | None) -> str:
    """What a favourite's picked song is about, as the AI described it when the station was saved ("" without)."""
    return str((favourite or {}).get("intent") or "").strip()


def favourite_perspective_label(favourite: dict) -> str:
    return perspective_label(station_setting_index(favourite_settings(favourite), "perspective"))


def change_favourite_setting(favourite_id: str, key: str) -> None:
    """One of a favourite's settings (FAVOURITE_SETTINGS). A playing favourite follows it at once: the service reads
    the favourite's settings with every tick and chooses the songs still to come anew (service.
    follow_station_settings)."""
    if key not in FAVOURITE_SETTINGS:
        return
    stations = load_radio_favourites()
    station = next((entry for entry in stations if entry.get("id") == favourite_id), None)
    if not station:
        return
    current = favourite_flag(favourite_settings(station), key) if key in FAVOURITE_FLAGS else \
        station_opener_level(favourite_settings(station)) if key == "vary_opener" else \
        station_setting_index(favourite_settings(station), key)
    heading = f"{({'perspective': 'Intent'}).get(key, key.capitalize())} of {plain(favourite_title(station))}"
    if key in FAVOURITE_FLAGS:
        heading, options = (f"Accept borderline for {plain(favourite_title(station))}",
                            ["Off: only songs the AI says fit", "On: also songs it calls borderline"])
        choice = xbmcgui.Dialog().select(heading, options, preselect=1 if current else 0)
        choice = None if choice is None or choice < 0 else choice == 1
    elif key == "vary_opener":
        options = [f"{name}: {text}" for name, text in zip(OPENER_LEVELS, OPENER_DESCRIPTIONS)]
        choice = xbmcgui.Dialog().select(f"Vary first song of {plain(favourite_title(station))}", options,
                                         preselect=current)
        choice = None if choice is None or choice < 0 or choice >= len(OPENER_LEVELS) else choice
    elif key == "variety":
        choice = dialog_slider_int(current, "Variety 0..9", 0, 9, 1)
    elif key == "rejectsize":
        choice = dialog_slider_int(current, "Do not repeat artist within N songs (0..20)", 0, 20, 1)
    elif key == "perspective":
        choice = select_perspective(heading, current, perspective_index(get_setting_int("mix_assist_station_perspective", 0)))
    elif key == "openness":
        choice = select_mix_openness(f"Character of {plain(favourite_title(station))}", current)
    else:
        choice = xbmcgui.Dialog().select(heading, list(RADIO_DRIFT_LABELS), preselect=current)
        choice = None if choice is None or choice < 0 else choice
    if choice is None or choice == current:
        return
    station[key] = choice
    if key == "vary_opener":
        log_radio(f"Radio mode: favourite {favourite_title(station)!r} has \"Vary first song\" "
                  f"{OPENER_LEVELS[choice]} (was {OPENER_LEVELS[current]}): "
                  + (f"it opens with {OPENER_COUNTS[choice]} songs chosen and checked in advance from its next start "
                     f"on" + (f" (songs chosen earlier for {OPENER_COUNTS[current]} still open its next start; the "
                              f"start after it has {OPENER_COUNTS[choice]})" if 0 < OPENER_COUNTS[current] < OPENER_COUNTS[choice]
                              and station.get("next_openers") else "") + "."
                     if OPENER_COUNTS[choice] else "it always opens with its picked song from its next start on."))
    if key == "perspective" and station.get("intent"):  # its description was from the old perspective
        log_radio(f"Radio mode: favourite {favourite_title(station)!r} has a new perspective; its saved description "
                  f"is dropped (the AI describes the picked song again at its next start): {station['intent']!r}")
        station["intent"] = ""
    save_radio_favourites(stations)
    state = get_radio_state()
    if state.get("favourite_id") == favourite_id:
        state["settings"] = favourite_settings(station)
        save_radio_state(state)
    xbmc.executebuiltin("Container.Refresh")


def play_radio_favourite(favourite_id: str) -> None:
    """A favourite always starts fresh from its picked song. With "Vary first song" Narrow or Broad (its own, else
    Radio's) it opens with the songs its previous start chose and checked in advance (open_radio_station)."""
    favourite = find_radio_favourite(favourite_id=favourite_id)
    if not favourite:
        notify("This favourite station no longer exists.", xbmcgui.NOTIFICATION_WARNING)
        return
    if start_radio_station(str(favourite["seed"]), favourite=favourite,
                           vary_opener=station_varies_opener(favourite_settings(favourite))):
        replace_with_radio_mode_menu()


def rename_radio_favourite(favourite_id: str) -> None:
    stations = load_radio_favourites()
    station = next((entry for entry in stations if entry.get("id") == favourite_id), None)
    if not station:
        return
    value = ask_text("Name of this station", plain(station.get("name") or ""))
    if value is None or not " ".join(value.split()):
        return
    station["name"] = " ".join(value.split())
    save_radio_favourites(stations)
    state = get_radio_state()
    if state.get("favourite_id") == favourite_id:
        state["name"] = station["name"]
        save_radio_state(state)
    xbmc.executebuiltin("Container.Refresh")


def remove_radio_favourite(favourite_id: str) -> None:
    stations = load_radio_favourites()
    station = next((entry for entry in stations if entry.get("id") == favourite_id), None)
    if not station or not xbmcgui.Dialog().yesno("Favourite stations", plain(f"Remove \"{favourite_title(station)}\" from the favourites?")):
        return
    save_radio_favourites([entry for entry in stations if entry.get("id") != favourite_id])
    remove_favourite_artwork(favourite_id)
    state = get_radio_state()
    if state.get("favourite_id") == favourite_id:
        state["favourite_id"] = ""
        save_radio_state(state)
    xbmc.executebuiltin("Container.Refresh")


def show_radio_info() -> None:
    state = get_radio_state()
    if radio_phase() != "playing":
        notify("No station is playing.", xbmcgui.NOTIFICATION_WARNING)
        return
    show_info_window(station_name(state) or "Radio station", radio_facts(state), radio_info_tabs(state),
                     lambda: show_info_pages("Radio station", radio_info_pages(state)))


def radio_info_pages(state: dict) -> list[tuple[str, str]]:
    """The station information as text pages (the drift without its chart)."""
    return [(tab["title"], plain(tab["text"])) for tab in radio_info_tabs(state, charts=False)]


def radio_info_tabs(state: dict, charts: bool = True) -> list[dict]:
    """Overview | What it is about | Drift (with its chart) | History."""
    events = [event for event in state.get("events") or [] if isinstance(event, dict)]
    drift = {"title": "Drift", "text": build_radio_drift(events)}
    data = drift_chart_series(events) if charts else None
    if data:
        drift["image"] = chart_path("drift")
        render_drift_chart(data, drift["image"], chart_font_path())
    return [
        {"title": "Overview", "text": build_radio_overview(state, events)},
        {"title": "What it is about", "text": build_radio_about(events, str(state.get("saved_intent") or ""))},
        drift,
        {"title": f"History ({len(events)})", "text": build_radio_history(events)},
    ]


def radio_facts(state: dict) -> str:
    started = next((event for event in state.get("events") or [] if event.get("kind") == "started"), {})
    picked = started.get('seed') or path_to_label(str(state.get('seed') or ''))
    if station_left_off(state):
        return f"Picked song: {picked} | {format_recent_when(state.get('stopped_ts')) or 'stopped'}"
    playing = format_play_time(int(time.time()) - int(state.get("playing_started_ts") or time.time()))
    return f"Picked song: {picked} | playing for {playing}"


def station_left_off(state: dict) -> bool:
    """A station as it left off (a recent station's state), not one that plays."""
    return state.get("phase") == "off" and bool(state.get("stopped_ts"))


def format_play_time(seconds: int) -> str:
    minutes = max(0, int(seconds)) // 60
    return f"{minutes // 60} h {minutes % 60:02d} min" if minutes >= 60 else f"{minutes} min"


def build_radio_overview(state: dict, events: list[dict]) -> str:
    """The station at a glance; its settings as it started, or as it follows them since they last changed."""
    started = next((event for event in events if event.get("kind") == "started"), {})
    changed = [event for event in events if event.get("kind") == "settings_changed"]
    current = dict(started, **{key: changed[-1][key] for key in ("parameters", "assisted", "openness", "drift",
                                                                  "perspective", "batch") if key in changed[-1]}) \
        if changed else started
    queue = state.get("queue") or []
    position = int(state.get("current_position") or 0)
    refills = [event for event in events if event.get("kind") in ("refill", "refill_unchecked")]
    checked = [event for event in refills if event.get("kind") == "refill" and event.get("checked")]
    kept = sum(len(event.get("added") or []) for event in checked)
    skipped = sum(int(event.get("skipped_count") or 0) for event in checked)
    lines = ([f"Station: {station_name(state)}"] if station_name(state) else []) + [
        f"Picked song: {started.get('seed') or path_to_label(str(state.get('seed') or ''))}",
    ] + ([f"Opened with: {', '.join(started['openers'])} (chosen and checked in advance by the favourite's "
          f"previous start)"] if started.get("openers") else []) + ([
        f"Last played: {format_sidecar_ts(state.get('playing_started_ts'))} to "
        f"{format_sidecar_ts(state.get('stopped_ts'))} ({radio_end_text(str(state.get('stop_reason') or ''))})",
        f"Left off at: {state.get('current_label') or ''} ({format_song_time(state.get('current_seconds'))})",
        f"Songs played: {int(state.get('played') or 0)} | still queued: {max(0, len(queue) - position - 1)}",
    ] if station_left_off(state) else [
        f"Playing since: {format_sidecar_ts(state.get('playing_started_ts'))} "
        f"({format_play_time(int(time.time()) - int(state.get('playing_started_ts') or time.time()))})",
        f"Now playing: {state.get('current_label') or ''}",
        f"Songs played: {int(state.get('played') or 0)} | coming up: {max(0, len(queue) - position - 1)}",
    ]) + [
        "",
        (f"MusicIP: {current['parameters']}" if " style " in f" {current.get('parameters') or ''}" else
         f"Source: sound engine, {current.get('parameters') or 'parameters not recorded'}"),
    ]
    if current.get("assisted"):
        lines.append(f"Checks: on | Character: {current.get('openness')} | "
                     f"Drift: {current.get('drift')}"
                     + (f" | Songs per refill: {current['batch']}" if current.get("batch") else "")
                     + (f" | Intent: {current['perspective']}" if current.get("perspective") else ""))
    else:
        lines.append("Checks: off for this station")
    if changed:
        lines.append(f"Settings changed while it plays: {len(changed)} time(s), last at "
                     f"{format_sidecar_ts(changed[-1].get('ts'))}")
    lines.append(f"Refills: {len(refills)} ({len(checked)} checked, {len(refills) - len(checked)} unchecked)")
    if kept or skipped:
        lines.append(f"Checked refills kept {kept} song(s) and skipped {skipped} "
                     f"({round(100 * kept / max(1, kept + skipped))} % kept).")
    return "\n".join(lines)


def build_radio_about(events: list[dict], saved_intent: str = "") -> str:
    """What the station was about: the picked song's description, then each refill's, newest first. A favourite's
    picked song keeps the description it was saved with (saved_intent), shown from the start."""
    blocks = []
    picked = "The picked song, as saved with the favourite" if saved_intent else "The picked song"
    for event in reversed(events):
        if not event.get("intent"):
            continue
        when = format_sidecar_ts(event.get("ts"))
        if event.get("kind") == "start_check":
            blocks.append(f"{when}  {picked}:\n{event['intent']}")
        else:
            blocks.append(f"{when}  Refill from {event.get('seed', '?')}:\n{event['intent']}")
    if not any(event.get("kind") == "start_check" and event.get("intent") for event in events) and saved_intent:
        blocks.append(f"{picked}:\n{saved_intent}")  # until the start check is done
    if not blocks:
        return "Not worked out yet. The AI describes the picked song when it checks the station's first songs."
    return "\n\n".join(blocks)


def dimension_value_text(key: str, value: float) -> str:
    if key == mix_assist_dimensions.ERA_KEY:
        return str(int(round(value)))
    dimension = next(d for d in mix_assist_dimensions.DIMENSIONS if d.key == key)
    return f"{value:.1f} {dimension.labels[max(0, min(4, int(round(value / 2.5))))]}"


def radio_profiles(events: list[dict]) -> list[tuple[int, dict]]:
    """The station's profile at each measurement: (time, profile), oldest first."""
    return [(int(event.get("ts") or 0), event["profile"]) for event in events
            if isinstance(event.get("profile"), dict) and event.get("kind") in ("start_check", "refill", "profile")]


def build_radio_drift(events: list[dict]) -> str:
    """The station's profile over time: where it started (the picked song), where it is, the course between."""
    profiles = radio_profiles(events)
    if not profiles:
        return "Drift is measured when the station's songs are checked."
    first, last = profiles[0][1], profiles[-1][1]
    lines = ["The station's profile starts as the picked song and moves with the songs the station adds; new songs "
             "are measured against it.", f"Measured {len(profiles)} time(s), last at {format_sidecar_ts(profiles[-1][0])}.", ""]
    moves = []
    for dimension in mix_assist_dimensions.DIMENSIONS + (None,):
        key = dimension.key if dimension else mix_assist_dimensions.ERA_KEY
        name = dimension.name if dimension else "Sounding year"
        values = [float(profile[key]) for _ts, profile in profiles if isinstance(profile.get(key), (int, float))]
        if not values:
            continue
        change = values[-1] - values[0]
        unit = " years" if not dimension else ""
        course = ", ".join(f"{value:.0f}" if not dimension else f"{value:.1f}" for value in values[-10:])
        lines.append(f"{name}: {dimension_value_text(key, values[0])} {ARROW} {dimension_value_text(key, values[-1])} "
                     f"({change:+.1f}{unit}) | course: {course}")
        moves.append((abs(change) / (5 if not dimension else 1), name, f"{change:+.1f}{unit}"))
    moved = [f"{name} ({change})" for size, name, change in sorted(moves, reverse=True)[:3] if size >= 0.3]
    lines.insert(3, ("Moved most: " + ", ".join(moved)) if moved else "The station has stayed close to the picked song.")
    lines.insert(4, "")
    return "\n".join(lines)


# The drift chart: one line per dimension; the seven scales share the left axis (0-10), the sounding year has
# its own on the right; the legend on the right says where each started and where it is now.
DIMENSION_COLORS = ("#E45756", "#4C9BE8", "#F2C14E", "#59C27A", "#B07AE8", "#F28E2B", "#4FD1C5", "#FFFFFF")
CHART_LINE_OPACITY = 0.7  # lines see-through, so crossings stay readable
DRIFT_PLOT = (64, 24, 740, 410)  # left, top, right, bottom of the plot in the chart (INFO_CHART_SIZE)
DRIFT_LEGEND_X = 840


def drift_chart_series(events: list[dict]) -> dict | None:
    """What the chart shows: times, one series per dimension, the year range; None without measurements."""
    profiles = radio_profiles(events)
    if not profiles:
        return None
    keys = [(d.key, d.name, "left") for d in mix_assist_dimensions.DIMENSIONS] + \
        [(mix_assist_dimensions.ERA_KEY, "Sounding year", "right")]
    series = []
    for (key, name, axis), color in zip(keys, DIMENSION_COLORS):
        values = [float(profile[key]) for _ts, profile in profiles if isinstance(profile.get(key), (int, float))]
        if len(values) == len(profiles):
            series.append({"key": key, "name": name, "axis": axis, "color": color, "values": values})
    years = [value for item in series if item["axis"] == "right" for value in item["values"]]
    return {"times": [ts for ts, _profile in profiles], "series": series, "years": year_range(years)}


def render_drift_chart(data: dict, path: str, font: str = "") -> str:
    series = [mix_assist_chart.Series(item["name"], mix_assist_chart.hex_color(item["color"]), item["values"], item["axis"])
              for item in data["series"]]
    return mix_assist_chart.render_chart(path, data["times"], series, INFO_CHART_SIZE, DRIFT_PLOT, (0, 10), data["years"],
                                         texts=drift_chart_texts(data), font_path=font,
                                         opacity=CHART_LINE_OPACITY)


def drift_chart_texts(data: dict) -> list:
    """The drift chart's text: the times below, where each dimension started and where it is now."""
    times = data["times"]
    same_day = time.strftime("%Y%m%d", time.localtime(times[0])) == time.strftime("%Y%m%d", time.localtime(times[-1]))
    clock = "%H:%M" if same_day else "%Y-%m-%d %H:%M"
    return line_chart_texts(data, time.strftime(clock, time.localtime(times[0])),
                            f"{time.strftime(clock, time.localtime(times[-1]))} | {len(times)} measurements",
                            [drift_legend_text(item["key"], item["values"][0], item["values"][-1])
                             for item in data["series"]])


def line_chart_texts(data: dict, first: str, last: str, legends: list[str],
                     left_range: tuple[int, int] = (0, 10)) -> list:
    """The axes (left_range on the left, years right), the first and last point below, the legend right: per series
    its name and a text; the right-hand series' name says it has the right-hand scale."""
    left, top, right, bottom = DRIFT_PLOT
    Text = mix_assist_chart.Text
    low_left, high_left = left_range
    texts = [Text(left - 14, bottom - (bottom - top) * (value - low_left) / (high_left - low_left) - 13, str(value),
                  align="right", size=20)
             for value in (low_left, (low_left + high_left) // 2, high_left)]
    low, high = data["years"]
    texts += [Text(right + 12, bottom - (bottom - top) * (year - low) / (high - low) - 13, str(year), size=20)
              for year in (low, (low + high) // 2, high)]
    texts.append(Text(left, bottom + 14, first, size=20))
    texts.append(Text(right, bottom + 14, last, align="right", size=20))
    for index, (item, legend) in enumerate(zip(data["series"], legends)):
        y = 12 + index * 56
        name = item["name"] + (" (right scale)" if item.get("axis") == "right" else "")
        texts.append(Text(DRIFT_LEGEND_X, y, name, mix_assist_chart.hex_color(item["color"]), size=21))
        texts.append(Text(DRIFT_LEGEND_X, y + 24, legend, size=19))
    return texts


def drift_legend_text(key: str, start: float, now: float) -> str:
    """"3.7 » 3.6 mostly played": both values, and the scale word for now; years as years."""
    if key == mix_assist_dimensions.ERA_KEY:
        return f"{int(round(start))} {ARROW} {int(round(now))}"
    return f"{start:.1f} {ARROW} {dimension_value_text(key, now)}"


def format_radio_event(event: dict) -> list[str]:
    kind = event.get("kind")
    if kind == "next_openers":
        if event.get("chosen"):
            return [f"Chosen for the favourite's next start (checked against the picked song): "
                    f"{', '.join(event['chosen'])}"]
        return [f"None of the songs for the favourite's next start fitted ({int(event.get('skipped_count') or 0)} "
                f"judged); it keeps what it had"]
    if kind == "started":
        lines = [f"Station picked: {event.get('seed', '?')}"]
        if event.get("openers"):
            lines.append(f"Opened with: {', '.join(event['openers'])}, chosen and checked in advance by the "
                         f"favourite's previous start")
        elif event.get("openers_why"):
            lines.append(f"Opened with the picked song: {event['openers_why']}")
        return lines
    if kind == "resumed":
        seconds = int(event.get("seconds") or 0)
        return [f"Resumed from the recent stations: {event.get('song', '?')}"
                + (f" at {format_song_time(seconds)}" if seconds else ""),
                f"It had stopped {format_sidecar_ts(event.get('left_ts'))} ({radio_end_text(event.get('left_why'))})"]
    if kind == "start_check":
        removed, added = event.get("removed") or [], event.get("added") or []
        if not removed and not added:
            return ["The first songs were checked: all fit"]
        lines = [f"The first songs were checked: {len(removed)} taken out, {len(added)} added"
                 + (f" ({event['examined']} examined from {event.get('lists', 1)} candidate list(s))"
                    if event.get("examined") else "")]
        lines += [f"- {entry.get('track', '?')} ({entry.get('reason', '')})" for entry in removed]
        return lines + [f"+ {label}" for label in added]
    if kind == "refill":
        added = event.get("added") or []
        how = "checked" if event.get("checked") else "unchecked (checks off)"
        if event.get("examined"):
            how += f", {event['examined']} examined from {event.get('lists', 1)} candidate list(s)"
        lines = [f"Refill from {event.get('seed', '?')}: {len(added)} song(s), {how}"] + [f"+ {label}" for label in added]
        skipped = event.get("skipped") or []
        if skipped:
            lines.append(f"skipped {event.get('skipped_count', len(skipped))} that didn't fit, e.g.:")
            lines += [f"x {entry.get('track', '?')} ({entry.get('reason', '')})" for entry in skipped[:5]]
        return lines
    if kind == "refill_unchecked":
        added = event.get("added") or []
        return [f"Refill from {event.get('seed', '?')}: {len(added)} song(s) unchecked, {event.get('reason', '')}"] + \
            [f"+ {label}" for label in added]
    if kind == "nothing_fitted":
        return [f"Nothing from {event.get('seed', '?')} fitted ({event.get('skipped_count', 0)} songs); "
                "trying an earlier song"]
    if kind == "playlist_edited":
        removed = event.get("removed") or []
        return [f"You took {len(removed)} song(s) out of the playlist"] + [f"- {label}" for label in removed]
    if kind == "settings_changed":
        outdated = int(event.get("outdated") or 0)
        return ["You changed the station's settings"
                + (f"; the {outdated} song(s) still to come are chosen anew" if outdated else "")] + \
            [f"* {change}" for change in event.get("changes") or []]
    if kind == "outdated_removed":
        removed = event.get("removed") or []
        return [f"{len(removed)} song(s) chosen with the old settings left the playlist"] + \
            [f"- {label}" for label in removed]
    if kind == "profile":
        return ["The late AI check updated the station's profile"]
    if kind == "musicip_failed":  # the kinds' names date from MusicIP
        return [f"No mix could be made ({event.get('error', '')}); the station tries again, less and less often"]
    if kind == "musicip_back":
        return ["Mixes can be made again"]
    return [str(kind)]


def build_radio_history(events: list[dict]) -> str:
    if not events:
        return "Nothing recorded yet."
    blocks = []
    for event in reversed(events):
        lines = format_radio_event(event)
        blocks.append("\n".join([f"{format_sidecar_ts(event.get('ts'))}  {lines[0]}"] + [f"    {line}" for line in lines[1:]]))
    return "\n\n".join(blocks)


def router(params: dict[str, str] | None = None) -> None:
    """Run the action of the add-on's URL (params: one given here instead, e.g. by the Info key)."""
    PENDING_DIRECTORY_ITEMS.clear()  # each call builds its own listing
    ensure_musicip_keymap_installed()
    params = parse_args() if params is None else params
    action = params.get("action", "")

    if not action:
        show_root()
        return

    if action == "mix_info":
        cache_path = params.get("cache_path", "").strip()
        if cache_path:
            show_mix_info(cache_path)
        else:
            show_selected_mix_info()
        return

    if action == "keyboard_info":
        run_selected_info_action()
        return

    if action == "mix_info_selected":
        show_selected_mix_info()
        return

    if action == "keyboard_remove_from_mix":
        run_selected_mix_keyboard_action("MusicIP.MixAction.Remove", "Remove from mix")
        return

    if action == "keyboard_more_like_this":
        run_selected_mix_keyboard_action("MusicIP.MixAction.MoreLikeThis", "More like this")
        return

    if action == "keyboard_less_like_this":
        run_selected_mix_keyboard_action("MusicIP.MixAction.LessLikeThis", "Less like this")
        return

    if action in ("mix_mode", "discovery_mode"):  # discovery_mode: the screen's name until 2026-10-30 (Kodi favourites)
        show_mix_mode_menu()
        return

    if action == "discovery_start":
        start_discovery_mode()
        return

    if action == "discovery_stop":
        stop_discovery_mode()
        return

    if action == "discovery_next":
        discovery_next_track()
        return

    if action == "discovery_mix_current":
        discovery_mix_from_current()
        return

    if action == "radio_mode":
        show_radio_mode_menu()
        return

    if action == "radio_on":
        turn_radio_on()
        return

    if action == "radio_tune":
        tune_radio()
        return

    if action == "radio_play":
        start_radio()
        return

    if action == "radio_retune":
        change_radio_station()
        return

    if action == "radio_start_seed":
        # From the library context menu (context_radio.py), run as an action: the current view stays.
        start_radio_from_song(params.get("seed", ""))
        return

    if action == "radio_start_collection":
        # From the context menu of an album, an artist or a genre (context_radio.py, roadmap I57).
        start_collection_radio(params.get("kind", ""), params.get("id", ""), params.get("name", ""))
        return

    if action == "mix_from_collection":
        # From the context menu of an album, an artist or a genre (context_mix.py, roadmap I57).
        open_collection_mix(params.get("kind", ""), params.get("id", ""), params.get("name", ""),
                            int(params.get("size") or get_playlist_size()))
        return

    if action == "radio_favourites":
        show_radio_favourites()
        return

    if action == "radio_save_favourite":
        save_station_as_favourite()
        return

    if action == "radio_play_favourite":
        play_radio_favourite(params.get("id", ""))
        return

    if action == "radio_favourite_setting":
        change_favourite_setting(params.get("id", ""), params.get("setting", ""))
        return

    if action == "radio_favourite_settings":
        choose_favourite_setting(params.get("id", ""))
        return

    if action == "radio_favourite_info":
        show_radio_favourite_info(params.get("id", ""))
        return

    if action == "radio_rename_favourite":
        rename_radio_favourite(params.get("id", ""))
        return

    if action == "radio_remove_favourite":
        remove_radio_favourite(params.get("id", ""))
        return

    if action == "mix_recent":
        show_recent_mixes()
        return

    if action == "mix_resume_recent":
        resume_recent_mix(params.get("id", ""), from_start=params.get("start") == "1")
        return

    if action == "mix_play":
        play_mix_from_start(params.get("cache_path", "").strip())
        return

    if action == "mix_rename":
        cache_path = params.get("cache_path", "").strip()
        if cache_path and xbmcvfs.exists(cache_path):
            rename_mix(cache_path)
        else:
            notify("This mix no longer exists.", xbmcgui.NOTIFICATION_WARNING)
        return

    if action == "mix_remove_recent":
        remove_recent_mix(params.get("id", ""))
        return

    if action == "radio_recent":
        show_recent_stations()
        return

    if action == "radio_resume_recent":
        resume_recent_station(params.get("id", ""))
        return

    if action == "radio_restart_recent":
        restart_recent_station(params.get("id", ""))
        return

    if action == "radio_recent_info":
        show_recent_station_info(params.get("id", ""))
        return

    if action == "radio_save_recent":
        save_recent_station_as_favourite(params.get("id", ""))
        return

    if action == "radio_remove_recent":
        remove_recent_station(params.get("id", ""))
        return

    if action == "radio_info":
        show_radio_info()
        return

    if action == "radio_stop":
        stop_radio()
        return

    if action == "saved_mixes":
        show_saved_mixes()
        return

    if action == "saved_mixes_by_date":
        date_key = params.get("date", "").strip()
        if not date_key:
            notify("No date was supplied.", xbmcgui.NOTIFICATION_ERROR)
            end_directory(HANDLE, succeeded=False, cacheToDisc=False)
            return
        show_saved_mixes_by_date(date_key)
        return

    if action == "cleanup_saved_mixes":
        date_key = params.get("date", "").strip()
        include_older = params.get("older") == "1"
        if not date_key:
            notify("No date was supplied.", xbmcgui.NOTIFICATION_ERROR)
            return
        try:
            removed = cleanup_saved_mixes_for_date(date_key, include_older=include_older)
        except Exception as exc:
            notify(str(exc), xbmcgui.NOTIFICATION_WARNING if "cancelled" in str(exc).lower() else xbmcgui.NOTIFICATION_ERROR)
            log_general(str(exc), xbmc.LOGERROR)
            return
        if include_older:
            notify(f"Removed {removed} stored mix(es) from {date_key} and older.")
        else:
            notify(f"Removed {removed} stored mix(es) from {date_key}.")
        xbmc.executebuiltin(f"Container.Update({build_saved_mixes_url()},replace)")
        return

    if action == "save_mix":
        cache_path = params.get("cache_path", "").strip()
        try:
            name = ask_and_save_mix(cache_path)
        except MusicIPError as exc:
            notify(str(exc), xbmcgui.NOTIFICATION_ERROR)
            return
        if name is None:
            return
        notify(f'Saved as "{name}".')
        xbmc.executebuiltin("Container.Refresh")
        return

    if action == "cleanup_saved_mix":
        cache_path = params.get("cache_path", "").strip()
        if not cache_path:
            notify("No stored mix path was supplied.", xbmcgui.NOTIFICATION_ERROR)
            return
        name = mix_name(get_saved_mix_metadata(cache_path)) if xbmcvfs.exists(cache_path) else ""
        if not xbmcgui.Dialog().yesno("Saved mixes", plain(
                f"Remove \"{name or os.path.basename(cache_path)}\" from the saved mixes? Its files are deleted."
                + (" The recent mixes keep it to resume." if recent_mix_entry(cache_path) else ""))):
            return
        try:
            delete_saved_mix_files(cache_path)
        except Exception as exc:
            notify(str(exc), xbmcgui.NOTIFICATION_WARNING if "cancelled" in str(exc).lower() else xbmcgui.NOTIFICATION_ERROR)
            log_general(str(exc), xbmc.LOGERROR)
            return
        notify("Removed mix.")
        xbmc.executebuiltin(f"Container.Update({build_saved_mixes_url()},replace)")
        return

    if action == "check_mix_consistency":
        cache_path = params.get("cache_path", "").strip()
        if not cache_path:
            notify("No saved mix was selected.", xbmcgui.NOTIFICATION_ERROR)
            return

        consistency = analyze_mix_consistency(cache_path)
        missing = int(consistency.get("missing_files") or 0)

        if missing:
            notify(f"Mix inconsistent: {missing} missing.", xbmcgui.NOTIFICATION_WARNING)
        else:
            notify("Mix consistency OK.")

        xbmc.executebuiltin("Container.Refresh")
        return

    if action == "update_library_before_repair":
        cache_path = params.get("cache_path", "").strip()
        if not cache_path:
            notify("No saved mix was selected.", xbmcgui.NOTIFICATION_ERROR)
            return

        show_update_library_before_repair(cache_path)
        xbmc.executebuiltin("Container.Refresh")
        return

    if action == "mix_assist_statistics":
        show_mix_assist_statistics()
        return

    if action == "mix_assist_statistics_reset":
        reset_mix_assist_statistics()
        return

    if action == "soundprint_setup":
        set_up_soundprint()
        return

    if action == "soundprint_analyse":
        start_soundprint_analysis()
        return

    if action == "soundprint_stop":
        stop_soundprint_analysis()
        return

    if action == "soundprint_status":
        show_soundprint_status()
        return

    if action in ("mix_assist_menu", "mix_assist_tidy_up", "mix_assist_undo", "mix_assist_edit_intent"):
        cache_path = params.get("cache_path", "").strip()
        if not cache_path:
            notify("No saved mix was selected.", xbmcgui.NOTIFICATION_ERROR)
            return
        if action == "mix_assist_menu":
            action = choose_from_mix_assist_menu(cache_path)
            if not action:
                return
        try:
            if action == "mix_assist_openness":
                if choose_mix_openness(cache_path):
                    notify("Saved. The checks use it for this mix from now on.")
            elif action == "mix_assist_perspective":
                if choose_mix_perspective(cache_path):
                    notify("Saved. Tidy up the mix to see it from the new perspective.")
            elif action == "mix_assist_rename":
                rename_mix(cache_path)
            elif action == "mix_assist_tidy_up":
                notify(mix_assist_result_message(run_mix_assist_on_saved_mix(cache_path)))
            elif action == "mix_assist_undo":
                undo_mix_assist_on_saved_mix(cache_path)
                notify("Checks: the changes were undone.")
            elif edit_mix_assist_intent(cache_path):
                notify("Saved. Tidy up the mix to apply it.")
        except mix_assist_claude.ClaudeError as exc:
            log_ai(f"Checks: {exc.kind}: {exc}", xbmc.LOGERROR)
            notify_mix_assist_error(exc.kind, exc, xbmcgui.NOTIFICATION_ERROR)
        except MusicIPError as exc:
            log_ai(f"Checks: {exc}", xbmc.LOGERROR)
            notify(str(exc), xbmcgui.NOTIFICATION_ERROR)
        xbmc.executebuiltin("Container.Refresh")
        return

    if action == "repair_mix":
        cache_path = params.get("cache_path", "").strip()
        if not cache_path:
            notify("No saved mix was selected.", xbmcgui.NOTIFICATION_ERROR)
            return

        try:
            ensure_repair_ready(cache_path)
            with BackgroundProgress("Repairing the mix") as progress:
                repaired = repair_saved_mix_foreground(cache_path, progress=progress)
        except MusicIPError as exc:
            notify(str(exc), xbmcgui.NOTIFICATION_WARNING if "cancelled" in str(exc).lower() else xbmcgui.NOTIFICATION_ERROR)
            log_general(str(exc), xbmc.LOGERROR)
            xbmc.executebuiltin("Container.Refresh")
            return

        notify(f"Repaired {repaired} track(s).")
        xbmc.executebuiltin("Container.Refresh")
        return

    if action == "generate_current_mix":
        generate_current_mix()
        return

    if action == "browse_mix":
        seed = params.get("seed", "").strip()
        if not seed:
            notify("No seed song was supplied.", xbmcgui.NOTIFICATION_ERROR)
            end_directory(HANDLE, succeeded=False, cacheToDisc=False)
            return
        size = int(params.get("size") or get_playlist_size())
        refresh = params.get("refresh") == "1"
        try:
            focus_index = int(params.get("focus_index", "-1"))
        except (TypeError, ValueError):
            focus_index = -1
        focus_token = params.get("focus_token", "").strip()
        browse_mix(
            seed,
            size,
            force_refresh=refresh,
            update_listing=refresh,
            focus_index=focus_index,
            focus_token=focus_token,
            refresh_token=params.get("nonce", "") if refresh else "",
        )
        return

    if action == "browse_saved_mix":
        cache_path = params.get("cache_path", "").strip()
        if not cache_path:
            notify("No stored mix path was supplied.", xbmcgui.NOTIFICATION_ERROR)
            end_directory(HANDLE, succeeded=False, cacheToDisc=False)
            return
        refresh = params.get("refresh") == "1"
        try:
            focus_index = int(params.get("focus_index", "-1"))
        except (TypeError, ValueError):
            focus_index = -1
        focus_token = params.get("focus_token", "").strip()
        browse_saved_mix(
            cache_path,
            force_refresh=refresh,
            update_listing=refresh,
            focus_index=focus_index,
            focus_token=focus_token,
            refresh_token=params.get("nonce", "") if refresh else "",
        )
        return

    if action == "play_track":
        path = params.get("path", "")
        if not path:
            xbmcplugin.setResolvedUrl(HANDLE, False, xbmcgui.ListItem())
            return
        play_track(path)
        return

    if action == "remove_track":
        seed = params.get("seed", "").strip()
        size = int(params.get("size") or get_playlist_size())
        try:
            index = int(params.get("index", "-1"))
        except (TypeError, ValueError):
            index = -1
        path = params.get("path", "")
        cache_path = params.get("cache_path", "").strip()

        try:
            ensure_remove_allowed_from_addon_container()
            removed_path = remove_track_from_mix(seed, size, index, path, cache_path=cache_path)
        except MusicIPError as exc:
            notify(str(exc), xbmcgui.NOTIFICATION_WARNING if "cancelled" in str(exc).lower() else xbmcgui.NOTIFICATION_ERROR)
            log_general(str(exc), xbmc.LOGERROR)
            return

        notify(f"Removed: {path_to_label(removed_path)}")
        if cache_path:
            xbmc.executebuiltin(f"Container.Update({build_saved_browse_url(cache_path)},replace)")
        else:
            xbmc.executebuiltin(f"Container.Update({build_browse_url(seed, size)},replace)")
        return

    if action == "more_like_this":
        seed = params.get("seed", "").strip()
        size = int(params.get("size") or get_playlist_size())
        try:
            index = int(params.get("index", "-1"))
        except (TypeError, ValueError):
            index = -1
        path = params.get("path", "")
        cache_path = params.get("cache_path", "").strip()

        try:
            ensure_remove_allowed_from_addon_container()
            report: dict = {}
            with BackgroundProgress("More like this") as progress:
                inserted = insert_more_like_this_into_mix(seed, size, index, path, cache_path=cache_path,
                                                          report=report, progress=progress)
        except MusicIPError as exc:
            notify(str(exc), xbmcgui.NOTIFICATION_WARNING if "cancelled" in str(exc).lower() else xbmcgui.NOTIFICATION_ERROR)
            log_general(str(exc), xbmc.LOGERROR)
            return

        notify(more_like_this_message(inserted, report))
        if cache_path:
            refresh_mix_container(build_saved_browse_url(cache_path, focus_index=index))
        else:
            refresh_mix_container(build_browse_url(seed, size, focus_index=index))
        return
    if action == "less_like_this":
        seed = params.get("seed", "").strip()
        size = int(params.get("size") or get_playlist_size())
        try:
            index = int(params.get("index", "-1"))
        except (TypeError, ValueError):
            index = -1
        path = params.get("path", "")
        cache_path = params.get("cache_path", "").strip()

        try:
            ensure_remove_allowed_from_addon_container()
            with BackgroundProgress("Less like this") as progress:
                removed = remove_less_like_this_from_mix(seed, size, index, path, cache_path=cache_path,
                                                         progress=progress)
        except MusicIPError as exc:
            notify(str(exc), xbmcgui.NOTIFICATION_WARNING if "cancelled" in str(exc).lower() else xbmcgui.NOTIFICATION_ERROR)
            log_general(str(exc), xbmc.LOGERROR)
            return

        notify(f"Removed {removed} track(s).")
        focus_index = max(0, index - 1)
        if cache_path:
            refresh_mix_container(build_saved_browse_url(cache_path, focus_index=focus_index))
        else:
            refresh_mix_container(build_browse_url(seed, size, focus_index=focus_index))
        return


    if action == "open_settings":
        open_settings()
        return

    notify(f"Unknown action: {action}", xbmcgui.NOTIFICATION_ERROR)
    end_directory(HANDLE, succeeded=False, cacheToDisc=False)


if __name__ == "__main__":
    try:
        router()
    except Exception as exc:  # pragma: no cover - defensive logging in Kodi runtime
        log_general(f"Unhandled error: {exc}", xbmc.LOGERROR)
        notify(str(exc), xbmcgui.NOTIFICATION_WARNING if "cancelled" in str(exc).lower() else xbmcgui.NOTIFICATION_ERROR)
        try:
            end_directory(HANDLE, succeeded=False, cacheToDisc=False)
        except Exception:
            pass
