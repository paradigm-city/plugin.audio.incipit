# -*- coding: utf-8 -*-
"""Incipit's background service: Radio, Discovery mode, the checks, saved mixes' consistency and the sound engine's analysis."""

from __future__ import annotations

import glob
import hashlib
import importlib
import json
import datetime
import os
import random
import re
import shutil
import sqlite3
import threading
import time
import urllib.parse
import unicodedata
from xml.etree import ElementTree

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs

import logs
from logs import ADDON_ID, log_ai, log_checks, log_discovery, log_general, log_mixing, log_radio, log_screen
from playback_screen import PlaybackScreen


ADDON = xbmcaddon.Addon()
ADDON_ID = ADDON.getAddonInfo("id")

DISCOVERY_INTERNAL_PLAYER_CHANGE_UNTIL = 0.0
METADATA_REFRESH_BATCH_SIZE = 5
METADATA_REFRESH_INTERVAL_SECONDS = 5
METADATA_REFRESH_MAX_ATTEMPTS = 3
TRACK_METADATA_CACHE_SCHEMA_VERSION = 1
METADATA_REFRESH_PENDING_VIEW_REFRESH = False
METADATA_REFRESH_LAST_SELECTION_TOKEN = ''
METADATA_REFRESH_LAST_REFRESH_TS = 0
METADATA_REFRESH_MIN_REFRESH_GAP_SECONDS = 2
SONG_METADATA_PROPERTIES = [
    "title", "artist", "displayartist", "album", "albumartist",
    "genre", "file", "year", "duration", "track", "thumbnail", "fanart",
]
SONG_METADATA_SAFE_PROPERTIES = [
    "title", "artist", "album", "genre", "year", "duration", "thumbnail", "fanart",
]


def mark_discovery_internal_player_change(seconds: float = 4.0) -> None:
    global DISCOVERY_INTERNAL_PLAYER_CHANGE_UNTIL
    DISCOVERY_INTERNAL_PLAYER_CHANGE_UNTIL = time.time() + float(seconds)


def discovery_internal_player_change_active() -> bool:
    return time.time() < DISCOVERY_INTERNAL_PLAYER_CHANGE_UNTIL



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


def log_discovery_mode(message: str, level: int = xbmc.LOGINFO) -> None:
    log_discovery(f"Discovery mode: {message}", level)


def execute_jsonrpc(method: str, params: dict | None = None) -> dict:
    payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": method,
    }
    if params:
        payload["params"] = params

    raw = xbmc.executeJSONRPC(json.dumps(payload))
    response = json.loads(raw)
    if "error" in response:
        raise RuntimeError(f"Kodi JSON-RPC error for {method}: {response['error']}")
    return response.get("result", {})


def parse_kodi_datetime(value: object) -> int:
    text = str(value or "").strip()
    if not text:
        return 0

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
        log_checks(f"Library freshness: could not read Kodi audio library properties: {exc}", xbmc.LOGERROR)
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


def get_repair_readiness_for_consistency(consistency: dict, mix_label: str = "", search: dict | None = None) -> dict:
    # The rule lives in the plugin module; the service only logs with its own setting.
    plugin = load_plugin_module()
    readiness = plugin.evaluate_repair_readiness(consistency, search)
    log_checks(plugin.format_repair_readiness_log(readiness, mix_label))
    return readiness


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
    try:
        return int(get_setting(name, str(default)))
    except (TypeError, ValueError):
        return default


def is_consistency_service_enabled() -> bool:
    return get_setting_bool("consistency_enabled", True)


def is_service_auto_repair_enabled() -> bool:
    return get_setting_bool("service_auto_repair_enabled", False)


def get_check_interval_seconds() -> int:
    minutes = max(1, get_setting_int("consistency_interval_minutes", 60))
    return minutes * 60


def get_profile_dir() -> str:
    profile = xbmcvfs.translatePath(ADDON.getAddonInfo("profile"))
    if not xbmcvfs.exists(profile):
        xbmcvfs.mkdirs(profile)
    return profile


DISCOVERY_BUFFER_SIZE = 10
DISCOVERY_REFILL_THRESHOLD = 5
DISCOVERY_BACKLOG_SIZE = 10



def load_json_file(path: str) -> dict:
    try:
        if not xbmcvfs.exists(path):
            return {}
        with xbmcvfs.File(path, "r") as handle:
            raw = handle.read()
        if not raw:
            return {}
        return json.loads(raw)
    except Exception as exc:
        log_general(f"Could not load JSON file {path!r}: {exc}", xbmc.LOGWARNING)
        return {}


def save_json_file(path: str, payload: dict) -> None:
    try:
        parent = os.path.dirname(path)
        if parent and not xbmcvfs.exists(parent):
            xbmcvfs.mkdirs(parent)
        with xbmcvfs.File(path, "w") as handle:
            handle.write(json.dumps(payload or {}, indent=2, ensure_ascii=False))
    except Exception as exc:
        log_general(f"Could not save JSON file {path!r}: {exc}", xbmc.LOGERROR)

def get_music_playlist() -> xbmc.PlayList:
    return xbmc.PlayList(xbmc.PLAYLIST_MUSIC)


class DiscoveryPlaybackMonitor(xbmc.Player):
    def _stop_discovery_from_player_event(self, event_name: str) -> None:
        if discovery_internal_player_change_active():
            log_discovery(f"Discovery mode: ignored {event_name} during internal player change.")
            return

        state = load_discovery_state()
        if not state.get("enabled"):
            return

        state["enabled"] = False
        state["stopped_ts"] = int(time.time())
        state["stop_reason"] = event_name
        state["resume_allowed"] = False
        state["ui_refresh_requested"] = True
        state["ui_refresh_ts"] = int(time.time())
        save_discovery_state(state)
        log_discovery(f"Discovery mode stopped because Kodi player event occurred: {event_name}.")

    def onPlayBackStopped(self) -> None:
        if discovery_internal_player_change_active():
            log_discovery("Discovery mode: ignored player_stop during internal player change.")
            return

        state = load_discovery_state()
        if not state.get("enabled"):
            return

        state["pending_player_stop"] = True
        state["pending_player_stop_ts"] = int(time.time())
        state["pending_player_stop_reason"] = "player_stop_event"
        save_discovery_state(state)
        log_discovery("Discovery mode: player_stop event received; deferring classification.")

    def onPlayBackEnded(self) -> None:
        if discovery_internal_player_change_active():
            log_discovery("Discovery mode: ignored player_end during internal player change.")
            return

        state = load_discovery_state()
        if not state.get("enabled"):
            return

        state["playlist_change_pending"] = True
        state["playlist_change_pending_ts"] = int(time.time())
        save_discovery_state(state)
        log_discovery("Discovery mode: player ended; playlist change pending.")

    def onPlayBackError(self) -> None:
        self._stop_discovery_from_player_event("player_error")


def discovery_state_path() -> str:
    return os.path.join(get_profile_dir(), "discovery_mode_state.json")


def get_discovery_excerpt_seconds() -> int:
    """The plugin's: one of its EXCERPT_STEPS."""
    return load_plugin_module().get_discovery_excerpt_seconds()


def get_discovery_offset_percent() -> int:
    try:
        value = int(ADDON.getSetting("discovery_offset_percent") or 33)
    except Exception:
        value = 33
    return max(0, min(90, value))


def load_discovery_state() -> dict:
    return load_json_file(discovery_state_path())


def save_discovery_state(state: dict) -> None:
    save_json_file(discovery_state_path(), state or {})


def discovery_song_label(song: dict) -> str:
    title = str(song.get("title") or "").strip()
    artist = song.get("artist") or song.get("displayartist") or ""
    if isinstance(artist, list):
        artist = ", ".join(str(item) for item in artist if item)

    artist = str(artist or "").strip()
    if artist and title:
        return f"{artist} - {title}"
    return title or path_to_label(str(song.get("file") or ""))


def get_song_duration_seconds(song: dict) -> int:
    try:
        duration = int(song.get("duration") or 0)
    except Exception:
        duration = 0

    if duration > 0:
        return duration

    song_id = song.get("songid")
    if song_id is None:
        return 0

    try:
        result = execute_jsonrpc(
            "AudioLibrary.GetSongDetails",
            {
                "songid": int(song_id),
                "properties": ["duration"],
            },
        )
        details = result.get("songdetails") or {}
        return max(0, int(details.get("duration") or 0))
    except Exception as exc:
        log_discovery(f"Discovery mode: could not read song duration for songid={song_id!r}: {exc}")
        return 0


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


def discovery_queue_entry(song: dict, excerpt_seconds: int, offset_percent: int) -> dict:
    file_path = str(song.get("file") or "").strip()
    duration = get_song_duration_seconds(song)
    offset = calculate_discovery_offset(duration, excerpt_seconds, offset_percent)
    return {
        "file": file_path,
        "label": discovery_song_label(song),
        "duration": duration,
        "offset": offset,
        "songid": song.get("songid"),
    }


def discovery_playlist_item(entry: dict) -> xbmcgui.ListItem:
    label = str(entry.get("label") or path_to_label(str(entry.get("file") or "")))
    item = xbmcgui.ListItem(label=label, offscreen=True)
    try:
        item.setProperty("StartOffset", str(int(entry.get("offset") or 0)))
    except Exception:
        pass
    try:
        item.setProperty("MusicIP.Discovery", "true")
        item.setProperty("MusicIP.DiscoveryFile", str(entry.get("file") or ""))
        item.setProperty("MusicIP.DiscoveryOffset", str(int(entry.get("offset") or 0)))
    except Exception:
        pass
    return item


def append_discovery_entry_to_playlist(entry: dict) -> bool:
    file_path = str(entry.get("file") or "").strip()
    if not file_path:
        log_discovery_mode("not appending empty playlist entry.", xbmc.LOGWARNING)
        return False
    try:
        get_music_playlist().add(file_path, discovery_playlist_item(entry))
        log_discovery_mode(
            f"appended playlist item: label={entry.get('label')!r}, "
            f"offset={entry.get('offset')}s, file={file_path!r}"
        )
        return True
    except Exception as exc:
        log_discovery_mode(f"could not append playlist item {file_path!r}: {exc}", xbmc.LOGERROR)
        return False


def state_playlist_position(state: dict, default: int = -1) -> int:
    try:
        value = state.get("current_playlist_position")
        if value is None:
            return default
        return int(value)
    except Exception:
        return default


def player_position() -> int:
    try:
        props = execute_jsonrpc("Player.GetProperties", {"playerid": 0, "properties": ["position"]})
        return int(props.get("position"))
    except Exception:
        return -1


def goto_music_playlist_position(position: int) -> None:
    execute_jsonrpc("Player.GoTo", {"playerid": 0, "to": int(position)})


def ensure_discovery_queue(state: dict, song_cache: list[dict]) -> tuple[dict, list[dict]]:
    queue = state.get("queue")
    if not isinstance(queue, list):
        queue = []

    excerpt_seconds = int(state.get("excerpt_seconds") or get_discovery_excerpt_seconds())
    offset_percent = int(state.get("offset_percent") or get_discovery_offset_percent())

    if not song_cache:
        song_cache = get_music_library_songs()

    log_discovery_mode(
        f"ensuring playlist buffer: current_queue={len(queue)}, "
        f"target={DISCOVERY_BUFFER_SIZE}, song_cache={len(song_cache)}"
    )

    added = 0
    attempts = 0
    max_attempts = max(50, DISCOVERY_BUFFER_SIZE * 10)

    while len(queue) < DISCOVERY_BUFFER_SIZE and song_cache and attempts < max_attempts:
        attempts += 1
        song = choose_discovery_song(song_cache)
        entry = discovery_queue_entry(song, excerpt_seconds, offset_percent)
        if not entry.get("file"):
            continue
        if append_discovery_entry_to_playlist(entry):
            queue.append(entry)
            added += 1

    state["queue"] = queue
    state["buffer_size"] = DISCOVERY_BUFFER_SIZE
    state["refill_threshold"] = DISCOVERY_REFILL_THRESHOLD

    if added:
        log_discovery_mode(f"playlist buffer appended {added} item(s); queue now {len(queue)}.")
    else:
        log_discovery_mode(
            f"playlist buffer appended no items. attempts={attempts}, "
            f"song_cache={len(song_cache)}, queue={len(queue)}",
            xbmc.LOGWARNING,
        )

    return state, song_cache


def refill_discovery_playlist_if_needed(state: dict, song_cache: list[dict]) -> tuple[dict, list[dict]]:
    if not state.get("enabled") or state.get("startup_in_progress"):
        return state, song_cache

    position = player_position()
    queue = state.get("queue")
    if not isinstance(queue, list):
        queue = []

    remaining = len(queue) - position - 1 if position >= 0 else len(queue)
    if remaining >= DISCOVERY_REFILL_THRESHOLD:
        return state, song_cache

    target_len = max(DISCOVERY_BUFFER_SIZE, (position if position >= 0 else 0) + 1 + DISCOVERY_BUFFER_SIZE)
    excerpt_seconds = int(state.get("excerpt_seconds") or get_discovery_excerpt_seconds())
    offset_percent = int(state.get("offset_percent") or get_discovery_offset_percent())

    if not song_cache:
        song_cache = get_music_library_songs()

    added = 0
    while len(queue) < target_len and song_cache:
        song = choose_discovery_song(song_cache)
        entry = discovery_queue_entry(song, excerpt_seconds, offset_percent)
        if not entry.get("file"):
            continue
        if append_discovery_entry_to_playlist(entry):
            queue.append(entry)
            added += 1

    state["queue"] = queue
    if added:
        save_discovery_state(state)
        log_discovery(
            f"Discovery mode: appended {added} item(s) at playlist end; "
            f"remaining_future={len(queue) - position - 1 if position >= 0 else len(queue)}."
        )

    return state, song_cache


def prune_discovery_playlist_backlog(state: dict) -> dict:
    if not state.get("enabled") or state.get("startup_in_progress"):
        return state

    position = player_position()
    if position <= DISCOVERY_BACKLOG_SIZE:
        return state

    queue = state.get("queue")
    if not isinstance(queue, list):
        return state

    remove_count = position - DISCOVERY_BACKLOG_SIZE
    if remove_count <= 0:
        return state

    removed = 0
    for _i in range(remove_count):
        try:
            execute_jsonrpc("Playlist.Remove", {"playlistid": 0, "position": 0})
            removed += 1
        except Exception as exc:
            log_discovery(f"Discovery mode: Playlist.Remove backlog prune failed: {exc}")
            break

    if removed <= 0:
        return state

    state["queue"] = queue[removed:]
    state["current_playlist_position"] = max(0, position - removed)
    state["playlist_pruned_count"] = int(state.get("playlist_pruned_count") or 0) + removed
    save_discovery_state(state)

    log_discovery(
        f"Discovery mode: pruned {removed} old playlist item(s); "
        f"backlog kept={DISCOVERY_BACKLOG_SIZE}, new_position={state.get('current_playlist_position')}."
    )
    return state


def update_discovery_current_from_playlist(state: dict) -> dict:
    if not state.get("enabled"):
        return state

    position = player_position()
    queue = state.get("queue")
    if not isinstance(queue, list) or position < 0 or position >= len(queue):
        return state

    entry = queue[position]
    current_file = str(entry.get("file") or "")
    if not current_file:
        return state

    previous_file = str(state.get("current_song") or "")
    previous_position = state_playlist_position(state, -1)

    if current_file != previous_file or position != previous_position:
        state["current_song"] = current_file
        state["current_label"] = str(entry.get("label") or path_to_label(current_file))
        state["current_playlist_position"] = position
        state["current_started_ts"] = int(time.time())
        state["current_offset_seconds"] = int(entry.get("offset") or 0)
        state["current_duration_seconds"] = int(entry.get("duration") or 0)
        state["current_seek_confirmed"] = False
        state["current_startoffset_requested"] = bool(int(entry.get("offset") or 0) > 0)
        state["playlist_change_pending"] = False
        state["ui_refresh_requested"] = True  # the Discovery screen shows the snippet and its artwork
        save_discovery_state(state)
        log_discovery(
            f"Discovery mode: current playlist item is now position={position}, "
            f"label={state.get('current_label')!r}, offset={state.get('current_offset_seconds')}s."
        )

    return state


def correct_current_playlist_offset_if_needed(state: dict) -> dict:
    if not state.get("enabled"):
        return state

    try:
        offset_seconds = int(state.get("current_offset_seconds") or 0)
    except Exception:
        offset_seconds = 0

    if offset_seconds <= 3:
        return state

    try:
        started_ts = int(state.get("current_started_ts") or 0)
    except Exception:
        started_ts = 0

    if started_ts <= 0 or int(time.time()) - started_ts < 2:
        return state

    if discovery_internal_player_change_active():
        return state

    try:
        player = xbmc.Player()
        if not player.isPlayingAudio():
            return state
        current_time = int(player.getTime() or 0)
    except Exception:
        return state

    if current_time < max(1, offset_seconds - 5):
        try:
            mark_discovery_internal_player_change(2.0)
            player.seekTime(float(offset_seconds))
            state["last_seek_correction_ts"] = int(time.time())
            state["last_seek_correction_from"] = current_time
            state["last_seek_correction_to"] = offset_seconds
            save_discovery_state(state)
            log_discovery(
                f"Discovery mode: corrected playlist playback position from {current_time}s "
                f"back to offset {offset_seconds}s."
            )
        except Exception as exc:
            log_discovery(f"Discovery mode: playlist offset correction failed: {exc}")

    return state


def advance_discovery_playlist(state: dict, song_cache: list[dict], reason: str) -> tuple[dict, list[dict]]:
    if not state.get("enabled"):
        return state, song_cache

    state, song_cache = refill_discovery_playlist_if_needed(state, song_cache)

    position = player_position()
    queue = state.get("queue") if isinstance(state.get("queue"), list) else []
    next_position = position + 1 if position >= 0 else 0

    if next_position >= len(queue):
        state, song_cache = ensure_discovery_queue(state, song_cache)
        queue = state.get("queue") if isinstance(state.get("queue"), list) else []

    if next_position < len(queue):
        mark_discovery_internal_player_change(3.0)
        try:
            goto_music_playlist_position(next_position)
            state["last_next_reason"] = reason
            state["last_next_ts"] = int(time.time())
            save_discovery_state(state)
            log_discovery(f"Discovery mode: advanced playlist to position {next_position} ({reason}).")
        except Exception as exc:
            log_discovery(f"Discovery mode: Player.GoTo next failed: {exc}")

    return update_discovery_current_from_playlist(state), song_cache


def get_music_library_songs() -> list[dict]:
    log_discovery_mode("loading Kodi music library songs for playlist buffer.")
    params = {
        "properties": ["title", "artist", "displayartist", "album", "duration", "file"],
        "sort": {"method": "random"},
    }

    try:
        result = execute_jsonrpc("AudioLibrary.GetSongs", params)
    except Exception as exc:
        log_discovery_mode(f"AudioLibrary.GetSongs with random sort failed: {exc}", xbmc.LOGWARNING)
        try:
            result = execute_jsonrpc(
                "AudioLibrary.GetSongs",
                {"properties": ["title", "artist", "displayartist", "album", "duration", "file"]},
            )
        except Exception as exc2:
            log_discovery_mode(f"AudioLibrary.GetSongs fallback failed: {exc2}", xbmc.LOGERROR)
            return []

    songs = result.get("songs") or []
    usable = []
    for song in songs:
        file_path = str(song.get("file") or "").strip()
        if file_path:
            usable.append(song)

    log_discovery_mode(f"loaded {len(usable)} usable song(s) from Kodi music library.")
    return usable


def choose_discovery_song(song_cache: list[dict]) -> dict:
    if not song_cache:
        return {}
    return random.choice(song_cache)


def kodi_is_loading_a_list() -> bool:
    """Kodi is still loading a list (or shows its busy dialog). A redraw now would make Kodi drop that list while it
    is being filled, which has crashed Kodi (findings F14); the service redraws a second later instead."""
    for condition in ("Container.IsUpdating", "Window.IsActive(busydialog)", "Window.IsActive(busydialognocancel)"):
        try:
            if xbmc.getCondVisibility(condition):
                return True
        except Exception:
            pass
    return False


def refresh_discovery_menu_if_visible() -> None:
    state = load_discovery_state()
    if not state.get("ui_refresh_requested") or kodi_is_loading_a_list():
        return

    try:
        container_folder = xbmc.getInfoLabel("Container.FolderPath")
    except Exception:
        container_folder = ""

    if not (is_addon_root(container_folder) or ADDON_ID in container_folder and
            ("action=mix_mode" in container_folder or "action=discovery_mode" in container_folder)):
        return

    state["ui_refresh_requested"] = False
    save_discovery_state(state)

    try:
        xbmc.executebuiltin("Container.Refresh")  # a refresh keeps the focused item (Container.Update resets it)
        log_discovery("Discovery mode: refreshed the visible add-on screen (root or Mix mode).")
    except Exception as exc:
        log_discovery(f"Discovery mode: could not refresh the add-on screen (root or Mix mode): {exc}")


def stop_discovery_playback(state: dict | None = None) -> dict:
    state = dict(state or load_discovery_state())
    state["enabled"] = False
    state["stopped_ts"] = int(time.time())
    state["resume_allowed"] = False
    state["startup_in_progress"] = False
    state["next_requested"] = False
    state["next_reason"] = ""
    state["pending_player_stop"] = False
    state["pending_player_stop_reason"] = ""
    state["mix_dialog_active"] = False
    state["mix_dialog_seed"] = ""
    state["mix_dialog_started_ts"] = 0
    state["mix_dialog_excerpt_seconds"] = 0
    if not state.get("stop_reason"):
        state["stop_reason"] = "manual_stop"
    save_discovery_state(state)
    try:
        xbmc.Player().stop()
    except Exception:
        pass
    return state


def handle_pending_discovery_player_stop(state: dict) -> dict:
    if not state.get("enabled") or not state.get("pending_player_stop"):
        return state

    try:
        pending_ts = int(state.get("pending_player_stop_ts") or 0)
    except Exception:
        pending_ts = 0

    if pending_ts > 0 and int(time.time()) - pending_ts < 1:
        return state

    try:
        player = xbmc.Player()
        still_playing = bool(player.isPlayingAudio())
    except Exception:
        still_playing = False

    if not still_playing:
        state["enabled"] = False
        state["stopped_ts"] = int(time.time())
        state["stop_reason"] = "player_stop"
        state["resume_allowed"] = False
        state["startup_in_progress"] = False
        state["pending_player_stop"] = False
        state["pending_player_stop_reason"] = ""
        state["next_requested"] = False
        state["next_reason"] = ""
        state["ui_refresh_requested"] = True
        state["ui_refresh_ts"] = int(time.time())
        save_discovery_state(state)
        log_discovery("Discovery mode stopped after confirmed Kodi player stop.")
        return state

    # In buffered playlist mode, Kodi emits player_stop-like events for
    # perfectly valid playlist transitions: manual Next, automatic GoTo(next),
    # and sometimes player-internal item changes. Do not convert such an event
    # into a second next request. Just clear it and let the playlist position
    # tracker update the current Discovery item.
    try:
        current_time = int(player.getTime() or 0)
    except Exception:
        current_time = 0

    try:
        offset_seconds = int(state.get("current_offset_seconds") or 0)
    except Exception:
        offset_seconds = 0

    state["pending_player_stop"] = False
    state["pending_player_stop_reason"] = ""

    # If Kodi restarted the item near the beginning although Discovery mode
    # expects an offset, correct the position. This also helps Previous/backlog
    # navigation when StartOffset is not applied by Kodi.
    if offset_seconds > 3 and current_time < max(1, offset_seconds - 5):
        try:
            mark_discovery_internal_player_change(2.0)
            player.seekTime(float(offset_seconds))
            state["last_seek_correction_ts"] = int(time.time())
            state["last_seek_correction_from"] = current_time
            state["last_seek_correction_to"] = offset_seconds
            save_discovery_state(state)
            log_discovery(
                f"Discovery mode: treated pending player_stop as playlist transition; "
                f"corrected from {current_time}s to {offset_seconds}s."
            )
        except Exception as exc:
            save_discovery_state(state)
            log_discovery(f"Discovery mode: pending transition seek correction failed: {exc}")
        return state

    save_discovery_state(state)
    log_discovery("Discovery mode: ignored pending player_stop because playback continues.")
    return state



def discovery_next_requested(state: dict) -> bool:
    return bool(state.get("enabled") and state.get("next_requested"))


def clear_discovery_next_request(state: dict) -> dict:
    state["next_requested"] = False
    state["next_reason"] = ""
    return state


def discovery_player_was_stopped_by_user(state: dict) -> bool:
    if not state.get("enabled"):
        return False

    current_song = str(state.get("current_song") or "").strip()
    if not current_song:
        return False

    started_ts = int(state.get("current_started_ts") or 0)
    if started_ts <= 0:
        return False

    # Kodi needs a short grace period after Player.play() before
    # Player.isPlayingAudio() becomes reliable.
    if int(time.time()) - started_ts < 3:
        return False

    try:
        return not xbmc.Player().isPlayingAudio()
    except Exception:
        return False


def discovery_needs_next_song(state: dict) -> bool:
    if not state.get("enabled") or state.get("mix_dialog_active"):
        return False

    try:
        started_ts = int(state.get("current_started_ts") or 0)
    except Exception:
        started_ts = 0

    try:
        last_ui_next_ts = int(state.get("last_ui_next_ts") or 0)
    except Exception:
        last_ui_next_ts = 0

    if last_ui_next_ts > 0 and int(time.time()) - last_ui_next_ts < 2:
        return False

    if started_ts <= 0:
        return False

    try:
        excerpt_seconds = int(state.get("excerpt_seconds") or get_discovery_excerpt_seconds())
    except Exception:
        excerpt_seconds = get_discovery_excerpt_seconds()

    return int(time.time()) - started_ts >= excerpt_seconds


def normalize_discovery_playback_path(path: str) -> str:
    if not path:
        return ""

    try:
        value = urllib.parse.unquote(str(path))
    except Exception:
        value = str(path)

    value = value.replace("\\", "/").strip().lower()

    while "//" in value and not value.startswith("smb://"):
        value = value.replace("//", "/")

    return value


def get_current_playing_file_for_discovery() -> str:
    try:
        player = xbmc.Player()
        if not player.isPlayingAudio():
            return ""
        return str(player.getPlayingFile() or "")
    except Exception as exc:
        log_discovery(f"Discovery mode: could not read current playing file: {exc}")
        return ""


def current_playback_belongs_to_discovery(state: dict) -> bool:
    current_file = get_current_playing_file_for_discovery()
    if not current_file:
        return True

    current_norm = normalize_discovery_playback_path(current_file)
    if not current_norm:
        return True

    queue = state.get("queue")
    if not isinstance(queue, list) or not queue:
        return True

    discovery_files = set()
    for entry in queue:
        if not isinstance(entry, dict):
            continue
        file_path = normalize_discovery_playback_path(str(entry.get("file") or ""))
        if file_path:
            discovery_files.add(file_path)

    if current_norm in discovery_files:
        return True

    expected = normalize_discovery_playback_path(str(state.get("current_song") or ""))
    if expected and current_norm == expected:
        return True

    log_discovery(
        f"Discovery mode: current playback is outside Discovery queue. "
        f"current={current_file!r}, queue_size={len(discovery_files)}."
    )
    return False


def stop_discovery_due_to_external_playback(state: dict) -> dict:
    state["enabled"] = False
    state["stopped_ts"] = int(time.time())
    state["stop_reason"] = "external_playback"
    state["resume_allowed"] = False
    state["startup_in_progress"] = False
    state["mix_dialog_active"] = False
    state["mix_dialog_seed"] = ""
    state["mix_dialog_started_ts"] = 0
    state["mix_dialog_excerpt_seconds"] = 0
    state["next_requested"] = False
    state["next_reason"] = ""
    state["pending_player_stop"] = False
    state["pending_player_stop_reason"] = ""
    state["playlist_change_pending"] = False
    state["ui_refresh_requested"] = True
    state["ui_refresh_ts"] = int(time.time())
    save_discovery_state(state)
    log_discovery("Discovery mode stopped because playback changed outside MusicIP.")
    try:
        refresh_discovery_menu_if_visible()
    except Exception as exc:
        log_discovery(f"Discovery mode: could not refresh menu after external playback takeover: {exc}")
    return state


def run_discovery_tick(song_cache: list[dict]) -> list[dict]:
    state = load_discovery_state()

    if state.get("startup_in_progress"):
        log_discovery("Discovery mode: startup in progress; service maintenance skipped.")
        return song_cache

    if not state.get("enabled"):
        return song_cache

    state = handle_pending_discovery_player_stop(state)
    if not state.get("enabled"):
        return song_cache

    if not state.get("startup_in_progress") and not current_playback_belongs_to_discovery(state):
        stop_discovery_due_to_external_playback(state)
        return song_cache

    if discovery_next_requested(state):
        state = clear_discovery_next_request(state)
        state, song_cache = advance_discovery_playlist(state, song_cache, "next_requested")
        return song_cache

    if state.get("mix_dialog_active"):
        state = handle_pending_discovery_player_stop(state)
        if not state.get("enabled"):
            return song_cache
        state = update_discovery_current_from_playlist(state)
        state, song_cache = refill_discovery_playlist_if_needed(state, song_cache)
        state = prune_discovery_playlist_backlog(state)
        state = update_discovery_current_from_playlist(state)
        state = correct_current_playlist_offset_if_needed(state)
        log_discovery("Discovery mode: mix dialog active; auto-skip paused.")
        return song_cache

    state = update_discovery_current_from_playlist(state)
    state, song_cache = refill_discovery_playlist_if_needed(state, song_cache)
    state = prune_discovery_playlist_backlog(state)
    state = update_discovery_current_from_playlist(state)
    state = correct_current_playlist_offset_if_needed(state)

    if discovery_player_was_stopped_by_user(state):
        state["enabled"] = False
        state["stopped_ts"] = int(time.time())
        state["stop_reason"] = "player_stop"
        state["resume_allowed"] = False
        state["ui_refresh_requested"] = True
        state["ui_refresh_ts"] = int(time.time())
        state["next_requested"] = False
        state["next_reason"] = ""
        state["pending_player_stop"] = False
        state["pending_player_stop_reason"] = ""
        save_discovery_state(state)
        log_discovery("Discovery mode stopped because Kodi player playback was stopped.")
        return song_cache

    if state.get("enabled") and discovery_needs_next_song(state):
        state, song_cache = advance_discovery_playlist(state, song_cache, "excerpt_elapsed")
        return song_cache

    return song_cache


def load_plugin_module():
    # Mix storage, consistency analysis and repair live in the plugin module (main.py).
    # Importing it has no side effects; the service's own main() is unrelated.
    return importlib.import_module("main")


# --- Radio mode ------------------------------------------------------------------------------
# The plugin scans stations (Discovery snippet playback) and picks one ("Pick this station").
# While it plays, the service follows the playlist, tops it up with new mixes seeded from
# the last queued song, prunes old songs, and stops the radio on the player's Stop or when other
# playback takes over. Pause does not stop it.

RADIO_REFILL_THRESHOLD = 3       # top up when fewer future songs remain
RADIO_BACKLOG_SIZE = 10          # played songs kept in the playlist
RADIO_REFILL_SEEDS = 3           # last queued songs tried as seed when a mix brings nothing new
RADIO_REFILL_RETRY_SECONDS = 60  # wait after a failed or empty top-up
RADIO_OUTAGE_MAX_WAIT_SECONDS = 600  # mixes failing again and again: the wait doubles up to this
RADIO_STOP_GRACE_SECONDS = 3     # playback must be stopped this long (gaps between songs are shorter)
RADIO_MAX_SEEN = 5000            # songs remembered per session to avoid repeats
RADIO_MAX_REJECTED = 5000        # songs the station's checks turned down, remembered while it plays
RADIO_CHECKED_THRESHOLD = 3      # with AI Mix Assist: top up when fewer songs remain (the check takes 1-2 minutes)
RADIO_CHECK_SIZE = 75            # candidates per checked refill (MusicIP's maximum was 75)
RADIO_START_KEEP_NEXT_SECONDS = 30  # the start check leaves the next song alone when the playing one ends sooner

# One AI Mix Assist check at a time, in a background thread; the radio tick applies its result. "stop" (an Event)
# asks it to end at its next step, when the station it was made for has gone (stop_stale_radio_check) or its
# settings changed ("outdated": its result is dropped, follow_station_settings).
RADIO_CHECK: dict = {"thread": None, "station": 0, "kind": "", "result": None, "fallback": [], "seed": "",
                     "superseded": False, "stop": None, "outdated": False}


class RadioCheckStopped(Exception):
    """A check was stopped: the station it was made for has gone."""


def radio_state_path() -> str:
    return os.path.join(get_profile_dir(), "radio_mode_state.json")


def load_radio_state() -> dict:
    return load_json_file(radio_state_path())


def save_radio_state(state: dict) -> None:
    save_json_file(radio_state_path(), state or {})


def radio_is_active() -> bool:
    return str(load_radio_state().get("phase") or "off") in ("seeking", "playing")


def remember_station(state: dict, why: str, final: bool = False) -> None:
    """Keep the station among the recent stations (main.remember_station), so it can be resumed where it left off."""
    try:
        load_plugin_module().remember_station(state, why, final=final)
    except Exception as exc:
        log_radio(f"Recent stations: could not keep the station ({why}): {exc}", xbmc.LOGWARNING)


def seek_to_resume_point(state: dict, current_file: str) -> None:
    """A station resumed from the recent stations begins its song at the point it had reached (the playlist item's
    StartOffset). When Kodi started the song from its beginning instead, the service seeks there, once, while that
    song plays within the first seconds of the playback; then the point is forgotten."""
    seconds = int(state.get("resume_seconds") or 0)
    song = str(state.get("resume_song") or "")
    if seconds <= 0 or not song:
        return
    if not current_file:
        return  # Kodi hasn't said yet what it plays
    plugin = load_plugin_module()
    waited = int(time.time()) - int(state.get("playing_started_ts") or 0)
    state.update(resume_seconds=0, resume_song="")
    key = normalize_discovery_playback_path
    if key(current_file) != key(song):
        log_radio(f"Recent stations: the resumed station plays {current_file!r}, not the song it was resumed at "
                  f"({song!r}); no seek.")
        return
    if waited > plugin.RECENT_RESUME_SEEK_SECONDS:
        log_radio(f"Recent stations: the resumed song started {waited} s ago; too late to seek to "
                  f"{plugin.format_song_time(seconds)}.")
        return
    try:
        player = xbmc.Player()
        at = float(player.getTime() or 0)
        if at < seconds - 5:
            player.seekTime(float(seconds))
            log_radio(f"Recent stations: Kodi started the resumed song at {plugin.format_song_time(at)}; sought to "
                      f"{plugin.format_song_time(seconds)}, where it had got to.")
        else:
            log_radio(f"Recent stations: the resumed song began at {plugin.format_song_time(at)}, where it had got to.")
    except Exception as exc:
        log_radio(f"Recent stations: could not seek the resumed song to {seconds} s: {exc}", xbmc.LOGWARNING)


def end_radio(state: dict, reason: str) -> dict:
    if str(state.get("phase") or "") == "playing":
        remember_station(state, reason, final=True)  # with what its checks turned down: a resume keeps it
    state.pop("rejected", None)  # only the playing station remembers what its checks turned down
    state.pop("rejected_with", None)
    state.update({
        "phase": "off",
        "stopped_ts": int(time.time()),
        "stop_reason": reason,
        "ui_refresh_requested": True,
        "ui_refresh_ts": int(time.time()),
    })
    save_radio_state(state)
    queue = state.get("queue") or []
    log_radio(f"Radio mode stopped: {reason}. Station {state.get('name') or ''!r}, played {int(state.get('played') or 0)} "
              f"song(s); last song {state.get('current_label') or ''!r} at position {state.get('current_position')} of "
              f"{len(queue)} queued.")
    return state


# The last summary of a playing station written to the log: a tick logs its summary only when it changed.
RADIO_TICK_SUMMARY = {"text": ""}


def log_radio_tick(summary: str) -> None:
    if summary != RADIO_TICK_SUMMARY["text"]:
        RADIO_TICK_SUMMARY["text"] = summary
        log_radio(f"Radio mode: {summary}")


def music_playlist_files() -> list[str] | None:
    """The music playlist's files in order; None when Kodi can't say."""
    try:
        items = execute_jsonrpc("Playlist.GetItems", {"playlistid": xbmc.PLAYLIST_MUSIC, "properties": ["file"]})
    except Exception as exc:
        log_radio(f"Radio mode: could not read the playlist: {exc}")
        return None
    return [str(item.get("file") or "") for item in (items or {}).get("items") or []]


def follow_playlist_edits(state: dict) -> str:
    """The listener edited the station's playlist. Songs taken out or moved: the station's queue becomes the
    playlist, so a refill comes when the playlist runs low, not when the queue as the station left it does
    (2026-11-01: 5 songs cut to 2, and the station stopped after them); the songs taken out stay seen, so they don't
    come back. Songs that aren't the station's (queued or played next from the library, a new playlist that still
    holds one of its songs, the add-on's own mix): the station ends, its context may be tainted (the listener's
    decision, 2026-11-01); returns the reason, else "". A playlist without any of the station's songs is left
    alone: other playback, which the tick ends the station for when it plays."""
    files = music_playlist_files()
    if files is None:
        return ""
    queue = state["queue"]
    key = normalize_discovery_playback_path
    if [key(file) for file in files] == [key(str(entry["file"])) for entry in queue]:
        return ""
    station: dict[str, list[dict]] = {}
    for entry in queue:
        station.setdefault(key(str(entry["file"])), []).append(entry)
    if not any(key(file) in station for file in files):
        return ""
    followed, added = [], []
    for file in files:
        mine = station.get(key(file))
        if mine:
            followed.append(mine.pop(0))
        elif file:
            added.append(file)
    if added:
        log_radio(f"Radio mode: {len(added)} song(s) in the playlist that aren't the station's (queued or played "
                  f"from the library, or a new playlist); the station ends, Kodi plays on:")
        for file in added:
            log_radio(f"Radio mode:   not the station's: {path_to_label(file)!r} ({file!r})")
        return "songs_added"
    removed = [entry for entries in station.values() for entry in entries]
    state["queue"] = followed
    if removed:
        add_radio_event(state, "playlist_edited", removed=[str(entry.get("label") or "") for entry in removed])
    log_radio(f"Radio mode: the playlist was edited: {len(queue)} queued before, {len(followed)} now"
              + (f", {len(removed)} taken out" if removed else ", the order changed")
              + "; the station follows the playlist.")
    for entry in removed:
        log_radio(f"Radio mode:   taken out: {entry.get('label')!r} ({entry['file']!r})")
    return ""


def run_radio_tick() -> None:
    state = load_radio_state()
    phase = str(state.get("phase") or "off")
    stop_stale_radio_check(state)

    if phase == "seeking":
        if int(time.time()) - int(state.get("tuning_started_ts") or 0) < RADIO_STOP_GRACE_SECONDS:
            return  # the plugin is still starting the snippet playback
        discovery = load_discovery_state()
        if not discovery.get("enabled") and not discovery.get("startup_in_progress"):
            # Tuning plays Discovery snippets; when they stop (player stop, other playback), so does the radio.
            end_radio(state, str(discovery.get("stop_reason") or "tuning_stopped"))
            return
        snippet = str(discovery.get("current_song") or "")
        if snippet and snippet != state.get("scan_song"):
            # The next snippet plays: the Radio screen shows it in its title, so it is redrawn (if it is open).
            state["scan_song"] = snippet
            state["ui_refresh_requested"] = True
            save_radio_state(state)
        return

    if phase != "playing":
        return

    now = int(time.time())
    try:
        playing = bool(xbmc.Player().isPlayingAudio())  # stays True while paused
    except Exception:
        playing = False

    if not playing:
        try:
            video = bool(xbmc.Player().isPlayingVideo())
        except Exception:
            video = False
        if video:  # other media: the station ends at once (a stop waits, as songs have short gaps)
            log_radio("Radio mode: a video plays.")
            end_radio(state, "other_media")
            return
        since = int(state.get("not_playing_since") or 0)
        if since <= 0:
            state["not_playing_since"] = now
            save_radio_state(state)
            log_radio(f"Radio mode: the player stopped playing audio; the station ends if it doesn't play again within "
                      f"{RADIO_STOP_GRACE_SECONDS} s.")
        elif now - since >= RADIO_STOP_GRACE_SECONDS and now - int(state.get("playing_started_ts") or 0) >= RADIO_STOP_GRACE_SECONDS:
            end_radio(state, "player_stop")
        return
    if int(state.get("not_playing_since") or 0) > 0:
        log_radio(f"Radio mode: playing again after {now - int(state['not_playing_since'])} s.")
    state["not_playing_since"] = 0
    try:  # where the playing song has got to: a station resumed from the recent stations begins there
        state["current_seconds"] = int(xbmc.Player().getTime() or 0)
    except Exception:
        pass

    queue = [entry for entry in state.get("queue") or [] if isinstance(entry, dict) and entry.get("file")]
    state["queue"] = queue
    just_started = now - int(state.get("playing_started_ts") or 0) < RADIO_STOP_GRACE_SECONDS
    if not just_started:  # a new station may still be replacing the old one's playlist
        reason = follow_playlist_edits(state)
        if reason:
            end_radio(state, reason)
            return
        queue = state["queue"]
    current_file = get_current_playing_file_for_discovery()
    queued = {normalize_discovery_playback_path(str(entry["file"])) for entry in queue}
    if current_file and normalize_discovery_playback_path(current_file) not in queued and not just_started:
        # A new station may still be replacing the old one's playback during the grace period.
        log_radio(f"Radio mode: {current_file!r} plays, which is not one of the station's {len(queue)} queued song(s).")
        end_radio(state, "external_playback")
        return

    position = player_position()
    if 0 <= position < len(queue):
        entry = queue[position]
        if state.get("current_position") != position or state.get("current_song") != entry["file"]:
            state["current_position"] = position
            state["current_song"] = entry["file"]
            state["current_label"] = entry.get("label") or path_to_label(entry["file"])
            state["played"] = int(state.get("played") or 0) + (1 if position > 0 else 0)
            state["ui_refresh_requested"] = True  # the Radio screen shows the song and its artwork
            add_to_station_history(state, entry["file"])
            log_radio(f"Radio mode: now playing {state['current_label']!r} (position {position}).")
            remember_station(state, "a new song")
    seek_to_resume_point(state, current_file)

    position = prune_radio_backlog(state, position)

    plugin = load_plugin_module()
    assisted = radio_mix_assist_enabled(plugin)
    follow_station_settings(state, plugin, position, assisted)
    if assisted:
        apply_radio_check(state, plugin, position)
        keep_radio_from_running_dry(state, plugin, position)
        if not state.get("start_checked") and not radio_check_busy():
            state["start_checked"] = True
            start_radio_start_check(state, plugin)
    else:
        drop_check_left_over()

    # Songs chosen with old settings play while new ones are chosen, but don't count as to come (they leave then).
    remaining = coming_song_count(state, position)
    outdated = sum(1 for entry in state["queue"] if entry.get("outdated"))
    threshold = RADIO_CHECKED_THRESHOLD if assisted else RADIO_REFILL_THRESHOLD
    next_refill = int(state.get("next_refill_ts") or 0)
    log_radio_tick(
        f"position {position} of {len(state['queue'])} queued, {remaining} to come (refill below {threshold})"
        + (f", {outdated} chosen with the old settings until new ones are ready" if outdated else "") + "; "
        f"checks {'on' if assisted else 'off'}; "
        + (f"{RADIO_CHECK['kind']} check {'running' if radio_check_running() else 'done, waiting to be applied'}; "
           if radio_check_busy() else "no check running; ")
        + (f"next refill not before {time.strftime('%H:%M:%S', time.localtime(next_refill))}." if next_refill > now
           else "refill allowed now."))
    if remaining < threshold and now >= next_refill and not radio_check_busy():
        log_radio(f"Radio mode: {remaining} song(s) to come, fewer than {threshold}: refilling"
                  f"{' (checked)' if assisted else ''}.")
        refill_radio_queue(state, checked=assisted)
    elif assisted and remaining >= threshold and not radio_check_busy():
        start_next_openers_check(state, plugin)

    refresh_station_artwork(state)
    save_radio_state(state)


RADIO_MAX_EVENTS = 200


def add_radio_event(state: dict, kind: str, **details) -> None:
    """Record what happened to the station (shown in "Station information")."""
    events = [event for event in state.get("events") or [] if isinstance(event, dict)]
    events.append(dict(details, kind=kind, ts=int(time.time())))
    state["events"] = events[-RADIO_MAX_EVENTS:]
    try:  # AI Mix Assist's statistics
        plugin = load_plugin_module()
        plugin.mix_assist_usage.emit(
            "radio", event=kind, checked=bool(details.get("checked")), added=len(details.get("added") or []),
            skipped=int(details.get("skipped_count") or 0), removed=len(details.get("removed") or []),
            reason=plugin.RADIO_UNCHECKED_REASONS.get(str(details.get("reason") or ""), "other"))
    except Exception:
        pass


def radio_song_label(state: dict, path: str) -> str:
    return next((str(entry.get("label")) for entry in state.get("queue") or [] if entry.get("file") == path and entry.get("label")),
                path_to_label(path))


def radio_mix_assist_enabled(plugin) -> bool:
    try:
        return bool(plugin.mix_assist_for_radio())
    except Exception:
        return False


def radio_station_id(state: dict) -> int:
    """Changes with every new station (each starts playing anew)."""
    return int(state.get("playing_started_ts") or 0)


def radio_check_running() -> bool:
    thread = RADIO_CHECK.get("thread")
    return thread is not None and thread.is_alive()


def radio_check_busy() -> bool:
    """A check is running, or its result waits to be applied."""
    return radio_check_running() or RADIO_CHECK.get("result") is not None


def start_radio_check(state: dict, kind: str, job, fallback=(), seed: str = "") -> None:
    """Run job() (an AI Mix Assist check) in a background thread; apply_radio_check() takes the result."""
    monitor = xbmc.Monitor()
    stop = threading.Event()

    def check() -> None:
        if monitor.abortRequested():
            raise RuntimeError("Kodi is shutting down.")
        if stop.is_set():
            raise RadioCheckStopped()

    def run() -> None:
        try:
            RADIO_CHECK["result"] = job(check)
        except RadioCheckStopped:
            RADIO_CHECK["result"] = {"stopped": True}
        except Exception as exc:
            RADIO_CHECK["result"] = {"error": exc}

    RADIO_CHECK.update(station=radio_station_id(state), kind=kind, result=None, fallback=list(fallback), seed=seed,
                       superseded=False, started=time.time(), stop=stop, outdated=False)
    RADIO_CHECK["thread"] = threading.Thread(target=run, daemon=True)
    RADIO_CHECK["thread"].start()
    log_radio(f"Radio mode: {kind} check started in the background (seed {seed!r}, {len(fallback)} unchecked song(s) "
              f"in reserve).")


def stop_stale_radio_check(state: dict) -> None:
    """A running check whose station has gone (a new station started, or the radio ended) is asked to stop at its
    next step, so it spends no more AI requests and the new station's start check need not wait for it. The AI
    request under way finishes first; its result is then dropped (apply_radio_check)."""
    stop = RADIO_CHECK.get("stop")
    if not radio_check_running() or stop is None or stop.is_set():
        return
    phase = str(state.get("phase") or "off")
    if phase == "playing" and RADIO_CHECK.get("station") == radio_station_id(state):
        return
    stop.set()
    seconds = time.time() - float(RADIO_CHECK.get("started") or time.time())
    log_radio(f"Radio mode: the {RADIO_CHECK.get('kind')} check for {RADIO_CHECK.get('seed')!r} (running for "
              f"{seconds:.0f} s) was made for "
              + ("an earlier station" if phase == "playing" else f"a station that has ended (radio {phase})")
              + "; stopping it at its next step (the AI request under way finishes first).")


# --- A playing station follows its settings at once (the listener's wish, 2026-11-20) --------------------------
# Before, a change applied from the station's next refill (songs per refill: from the next station), so the songs
# already queued, up to two refills' worth, still came from the old settings; and a favourite's change could be lost
# (F59). Now each tick compares what the station's songs are chosen with (main.station_settings_now) with what it
# last followed ("applied_settings"). On a change, a check under way is stopped and its result dropped, and the songs
# still to come are marked "outdated": they play on until songs chosen with the new settings are there (a refill
# starts at once, as they don't count as to come), then leave the playlist (drop_outdated_songs). Before the check of
# the first songs is done, that check runs again with the new settings instead. Songs per refill alone changes no
# songs: the next refill has the new size.

# The favourites file as last read for the playing favourite: (favourite id, modification stamp, its settings).
FAVOURITE_READ: dict = {"key": None, "settings": None}


def follow_favourite_settings(state: dict, plugin) -> None:
    """A playing favourite's own settings, read from the favourites (which its "Station settings..." changes) when the
    file has changed: the plugin also writes them into the radio state, but a tick saving the state at the same time
    would undo that (F59)."""
    favourite_id = str(state.get("favourite_id") or "")
    if not favourite_id:
        return
    try:
        stat = os.stat(plugin.radio_favourites_path())
    except OSError:
        return
    key = (favourite_id, stat.st_mtime_ns, stat.st_size)
    if FAVOURITE_READ["key"] != key:
        favourite = plugin.find_radio_favourite(favourite_id=favourite_id)
        FAVOURITE_READ.update(key=key, settings=plugin.favourite_settings(favourite) if favourite else None)
    settings = FAVOURITE_READ["settings"]
    if settings is not None and settings != state.get("settings"):
        state["settings"] = dict(settings)


def follow_station_settings(state: dict, plugin, position: int, assisted: bool) -> bool:
    """Apply a change of the playing station's settings at once (see above). Returns whether they changed."""
    follow_favourite_settings(state, plugin)
    settings = state.get("settings") if isinstance(state.get("settings"), dict) else None
    now = plugin.station_settings_now(settings, assisted)
    before = state.get("applied_settings")
    state["applied_settings"] = now
    if not isinstance(before, dict):  # a station started before 2026-11-20: from now on
        return False
    changes = plugin.station_setting_changes(before, now)
    if not changes:
        return False
    own = sorted(key for key in (settings or {}) if before.get(key) != now.get(key))
    source = (f"a favourite; its own: {', '.join(own) or 'none of these'}, the rest Radio's" if state.get("favourite_id")
              else "Radio's settings")
    log_radio(f"Radio mode: the station's settings changed while it plays ({source}): {'; '.join(changes)}.")
    if before.get("batch") != now["batch"]:
        state["batch"] = now["batch"]
        log_radio(f"Radio mode: songs per refill is {now['batch']} from the next refill on.")
    choosing = [key for key, _name in plugin.STATION_SETTING_NAMES if key != "batch" and before.get(key) != now[key]]
    outdated = choose_coming_songs_anew(state, plugin, position, assisted) if choosing else 0
    add_radio_event(state, "settings_changed", changes=changes, outdated=outdated, **plugin.station_setting_labels(now))
    state["ui_refresh_requested"] = True  # Station information and the Radio screen show the settings
    if choosing:
        try:
            plugin.notify("Station settings changed: the coming songs are chosen anew.")
        except Exception:
            pass
    return True


def outdate_radio_check(state: dict, why: str) -> None:
    """The check under way (or waiting to be applied) judges with settings that no longer hold: stop it at its next
    step, drop its result (apply_radio_check). A check of the first songs runs again afterwards."""
    if not radio_check_busy() or RADIO_CHECK.get("station") != radio_station_id(state):
        return
    RADIO_CHECK["outdated"] = True
    stop = RADIO_CHECK.get("stop")
    running = radio_check_running()
    if running and stop is not None:
        stop.set()
    if RADIO_CHECK.get("kind") == "start":
        state["start_checked"] = False
    seconds = time.time() - float(RADIO_CHECK.get("started") or time.time())
    log_radio(f"Radio mode: the {RADIO_CHECK.get('kind')} check for {RADIO_CHECK.get('seed')!r} ({seconds:.0f} s) "
              f"judged with {why}; "
              + ("stopping it at its next step (the AI request under way finishes first); " if running else "")
              + "its result will be dropped.")


def choose_coming_songs_anew(state: dict, plugin, position: int, assisted: bool) -> int:
    """The songs still to come were chosen with the old settings: they become "outdated" and the next refill (now)
    replaces them. Returns how many. Before the check of the first songs is done, it judges them with the new
    settings instead (0)."""
    outdate_radio_check(state, "the old settings")
    if assisted and not state.get("start_checked"):
        log_radio("Radio mode: the check of the first songs (to come) judges them with the new settings; it takes out "
                  "what doesn't fit.")
        return 0
    queue = state["queue"]
    playing = position if position >= 0 else int(state.get("current_position") or 0)
    coming = [entry for index, entry in enumerate(queue) if index > playing and not entry.get("outdated")]
    for entry in coming:
        entry["outdated"] = True
    state["next_refill_ts"] = 0  # at once, also after a failed or empty refill
    state["refill_seed_offset"] = 0
    if coming:
        log_radio(f"Radio mode: the {len(coming)} song(s) still to come were chosen with the old settings; they play on "
                  f"until songs chosen with the new ones are there, then leave (not the playing song, nor the next one "
                  f"when the playing song is about to end):")
        for entry in coming:
            log_radio(f"Radio mode:   chosen with the old settings: {entry.get('label')!r} ({entry['file']!r})")
    else:
        log_radio("Radio mode: no songs to come yet; the next refill is chosen with the new settings.")
    return len(coming)


def coming_song_count(state: dict, position: int) -> int:
    """Songs to come after the playing one, not counting those chosen with the station's old settings."""
    queue = state["queue"]
    coming = queue[position + 1:] if position >= 0 else queue
    return sum(1 for entry in coming if not entry.get("outdated"))


def drop_outdated_songs(state: dict, plugin) -> int:
    """Songs chosen with the station's new settings are being queued: those chosen with its old ones leave the
    playlist, except the playing song and the next one when the playing song is about to end (Kodi may have it
    ready; as for the check of the first songs). They no longer count as seen, so a later refill may bring them back
    if they fit the new settings. Returns how many left."""
    queue = state["queue"]
    if not any(entry.get("outdated") for entry in queue):
        return 0
    position = max(player_position(), int(state.get("current_position") or 0))
    protected = position + (1 if playing_song_seconds_left() < RADIO_START_KEEP_NEXT_SECONDS else 0)
    removed = []
    for index in range(len(queue) - 1, -1, -1):
        entry = queue[index]
        if not entry.get("outdated"):
            continue
        if index <= protected:  # it plays, has played, or is about to: it stays
            entry.pop("outdated", None)
            continue
        try:
            execute_jsonrpc("Playlist.Remove", {"playlistid": 0, "position": index})
        except Exception as exc:
            log_radio(f"Radio mode: removing a song chosen with the old settings failed: {exc}")
            entry.pop("outdated", None)
            continue
        queue.pop(index)
        removed.insert(0, entry)
    gone = {plugin.normalize_track_identity(str(entry["file"])) for entry in removed}
    state["seen"] = [identity for identity in state.get("seen") or [] if identity not in gone]
    log_radio(f"Radio mode: {len(removed)} song(s) chosen with the old settings leave the playlist (songs up to "
              f"position {protected} were left alone); {len(queue)} queued now.")
    for entry in removed:
        log_radio(f"Radio mode:   taken out: {entry.get('label')!r} ({entry['file']!r})")
    if removed:
        add_radio_event(state, "outdated_removed", removed=[str(entry.get("label") or "") for entry in removed])
    return len(removed)


def drop_check_left_over() -> None:
    """The checks were turned off while one ran: its result is never applied, so drop it once it is there (else the
    station would wait for it, and never refill: F60)."""
    if radio_check_running() or RADIO_CHECK.get("result") is None:
        return
    kind = RADIO_CHECK.get("kind")
    RADIO_CHECK.update(thread=None, result=None, fallback=[], seed="", superseded=False, outdated=False)
    log_radio(f"Radio mode: the checks are off now; the {kind} check's result is dropped.")


def start_radio_start_check(state: dict, plugin) -> None:
    """The station's first songs and the largest mix for the picked song, held to "More like this" for it."""
    seed = str(state.get("seed") or "")
    queue = state.get("queue") or []
    # A favourite's openers were checked in advance against the picked song's description: not judged again.
    ready = [str(entry["file"]) for entry in queue if entry.get("opener") and entry.get("checked")]
    files = [str(entry["file"]) for entry in queue if not (entry.get("opener") and entry.get("checked"))]
    tracks = [seed] + [track for track in files if plugin.normalize_track_identity(track) != plugin.normalize_track_identity(seed)]
    if seed:
        log_radio(f"Radio mode: the checks look at the station's first {len(tracks) - 1} song(s) and the mix "
                 f"for the picked song"
                  + (f"; the {len(ready)} song(s) it opened with were checked in advance and stay." if ready else "."))
        settings = state.get("settings") if isinstance(state.get("settings"), dict) else None
        saved_intent = str(state.get("saved_intent") or "")  # a favourite's: judged against, not asked for again
        if saved_intent:
            log_radio(f"Radio mode: the favourite's saved description of the picked song is judged against: "
                      f"{saved_intent!r}")
        years = plugin.station_years(seed, settings, saved_intent)  # an Epoch station's time
        start_radio_check(state, "start", lambda check: plugin.check_radio_start(
            tracks, plugin.station_batch_size(state), check=check, settings=settings, intent=saved_intent,
            years=years, **({"checked": ready} if ready else {})), seed=seed)


def playing_song_seconds_left() -> float:
    """Seconds until the playing song ends; 0 when unknown."""
    try:
        player = xbmc.Player()
        return max(0.0, float(player.getTotalTime() or 0) - float(player.getTime() or 0))
    except Exception:
        return 0.0


def apply_radio_start_check(state: dict, plugin, position: int, result: dict) -> None:
    """The start check's songs become the station's next songs: the first songs that fit stay where they are, the
    others leave (not the playing song, nor the next one when the playing song is about to end), the new ones come
    after them. Without a measurement (checked False) the first songs stay as they are."""
    state["intent"] = result.get("intent") or ""
    state["reference"] = result.get("reference")
    if result.get("name") and not state.get("favourite_id"):
        state["name"] = result["name"]
        state["ui_refresh_requested"] = True  # the Radio screen (and the first screen) show the name
    if result.get("checked") is False:
        log_radio("Radio mode: the checks couldn't measure the first songs; they stay unchecked.")
        add_radio_event(state, "start_check", unchecked=True, intent=state["intent"], profile=state["reference"],
                        name=result.get("name") or "")
        return
    chosen = [str(path) for path in result.get("chosen") or []]
    fitting = {plugin.normalize_track_identity(path) for path in chosen}
    not_fitting = result.get("not_fitting") or []
    reasons = {plugin.normalize_track_identity(str(entry.get("path", ""))): entry for entry in not_fitting}
    protected = position + (1 if playing_song_seconds_left() < RADIO_START_KEEP_NEXT_SECONDS else 0)
    removed_songs = []
    for index in range(len(state["queue"]) - 1, -1, -1):
        entry = state["queue"][index]
        if plugin.normalize_track_identity(str(entry["file"])) in fitting:
            entry["checked"] = True
            continue
        if entry.get("opener") and entry.get("checked"):  # checked in advance, not judged by this check
            continue
        # The playing song (and perhaps the next), or the song the station opened with (the picked song, or for a
        # favourite one near it: main.recent_openers).
        if index <= protected or index == 0:
            continue
        try:
            execute_jsonrpc("Playlist.Remove", {"playlistid": 0, "position": index})
        except Exception as exc:
            log_radio(f"Radio mode: removing a song that doesn't fit failed: {exc}")
            continue
        state["queue"].pop(index)
        reason = reasons.get(plugin.normalize_track_identity(str(entry["file"])), {}).get("reason", "")
        removed_songs.insert(0, {"track": entry.get("label") or path_to_label(str(entry["file"])), "reason": reason})
    queued = {plugin.normalize_track_identity(str(entry["file"])) for entry in state["queue"]}
    new = [path for path in chosen if plugin.normalize_track_identity(path) not in queued]
    first_new = len(state["queue"])
    if new:
        append_radio_tracks(state, plugin, str(state.get("seed") or ""), new, checked=True)
    removed_labels = {entry["track"] for entry in removed_songs}
    add_radio_event(state, "start_check", removed=removed_songs,
                    added=[str(entry.get("label") or "") for entry in state["queue"][first_new:]],
                    kept=len(chosen) - len(new), skipped_count=len(not_fitting),
                    examined=result.get("examined") or 0, lists=result.get("lists") or 1,
                    skipped=[{"track": entry.get("label", ""), "reason": entry.get("reason", "")}
                             for entry in not_fitting if entry.get("label", "") not in removed_labels][:10],
                    intent=state["intent"], profile=state["reference"], name=result.get("name") or "")
    log_radio(f"Radio mode: the checks took out {len(removed_songs)} of the first songs and added {len(new)}"
              f" (songs up to position {protected} were left alone).")
    for entry in removed_songs:
        log_radio(f"Radio mode:   taken out: {entry['track']!r}: {entry['reason']}")


def start_next_openers_check(state: dict, plugin) -> None:
    """Once per start of a favourite with "Vary first song" Narrow or Broad, when its first songs are checked and no
    refill is due: choose the songs its next start opens with (2 or 5), checked in the background against the picked
    song's description (main.check_radio_openers), so that start plays no song unchecked. Stations that aren't favourites have no next
    start; a station saved as a favourite while it plays chooses them then."""
    favourite_id = str(state.get("favourite_id") or "")
    if not favourite_id or not state.get("start_checked") or state.get("next_openers_started"):
        return
    favourite = plugin.find_radio_favourite(favourite_id=favourite_id)
    if not favourite or not plugin.station_varies_opener(plugin.favourite_settings(favourite)):
        return
    state["next_openers_started"] = True  # once: if the station stops first, the songs chosen before stay
    seed = str(state.get("seed") or "")
    settings = plugin.favourite_settings(favourite)
    intent = str(state.get("saved_intent") or state.get("intent") or "")
    years = plugin.station_years(seed, settings, intent)
    recent = [str(entry["file"]) for entry in plugin.recent_openers(favourite)]
    leave_out = sorted(set(state.get("seen") or []) | rejected_songs(state, plugin)
                       | {plugin.normalize_track_identity(path) for path in recent})
    # The picked song opens the next start too, unless it opened one of the last starts or played in this one.
    with_picked = plugin.normalize_track_identity(seed) not in set(leave_out)
    key = plugin.next_openers_key(favourite)
    count = plugin.station_opener_count(settings)
    log_radio(f"Radio mode: choosing the {count} song(s) favourite {plugin.favourite_title(favourite)!r} opens with "
              f"next time (\"Vary first song\" {plugin.opener_level_text(settings)}): "
              + ("the picked song first (it didn't open one of the last starts, nor play in this one), then "
                 if with_picked else
                 "not the picked song (it opened one of the last starts, or played in this one); ")
              + f"the picked song's mix without the {len(leave_out)} song(s) this start had or turned down and its "
                f"recent openers, judged against "
              + (f"its saved description: {intent!r}." if state.get("saved_intent") else
                 f"this start's description: {intent!r}." if intent else "the picked song."))
    start_radio_check(state, "openers", lambda check: dict(plugin.check_radio_openers(
        seed, count, RADIO_CHECK_SIZE, check=check, settings=settings, intent=intent, years=years,
        leave_out=leave_out, with_picked=with_picked), key=key, favourite_id=favourite_id), seed=seed)


def apply_next_openers_check(state: dict, plugin, result: dict) -> None:
    """Keep the songs the openers check chose with the favourite, for its next start."""
    chosen = [str(path) for path in result.get("chosen") or []][:plugin.MAX_OPENERS]
    favourite_id = str(result.get("favourite_id") or "")
    if not chosen:
        log_radio("Radio mode: none of the songs for the favourite's next start fitted; it keeps what it had (else "
                  "it opens with the picked song).")
        add_radio_event(state, "next_openers", chosen=[], skipped_count=len(result.get("not_fitting") or []))
        return
    entries = [{"file": path, "label": plugin.radio_seed_label(path)} for path in chosen]
    if not plugin.save_next_openers(favourite_id, entries, dict(result.get("key") or {})):
        log_radio("Radio mode: the favourite is gone; the songs chosen for its next start are dropped.")
        return
    labels = [entry["label"] for entry in entries]
    add_radio_event(state, "next_openers", chosen=labels, skipped_count=len(result.get("not_fitting") or []),
                    picked=bool(result.get("picked")))
    log_radio(f"Radio mode: the favourite's next start opens with {labels!r} (checked against the picked song's "
              f"description, with Character {result.get('key', {}).get('openness')} and Intent "
              f"{result.get('key', {}).get('perspective')}).")


def keep_radio_from_running_dry(state: dict, plugin, position: int) -> None:
    """The last song plays and the refill check is still running: queue the mix's songs unchecked now, or the
    player would stop (and with it the radio). The check's songs are then not added; its profile still counts."""
    if not radio_check_running() or RADIO_CHECK["kind"] != "refill" or RADIO_CHECK["superseded"]:
        return
    if RADIO_CHECK["station"] != radio_station_id(state) or position < 0 or position < len(state["queue"]) - 1:
        return
    RADIO_CHECK["superseded"] = True
    log_radio("Radio mode: the refill check is taking long; adding the mix's songs unchecked so the music goes on.")
    append_radio_tracks(state, plugin, RADIO_CHECK["seed"], RADIO_CHECK["fallback"],
                        event={"kind": "refill_unchecked", "reason": "the AI check took too long"})


def log_radio_check_result(kind: str, result: dict) -> None:
    seconds = time.time() - float(RADIO_CHECK.get("started") or time.time())
    if result.get("stopped"):
        log_radio(f"Radio mode: {kind} check stopped after {seconds:.0f} s.")
        return
    if result.get("error") is not None:
        log_radio(f"Radio mode: {kind} check failed after {seconds:.0f} s.")
        return
    log_radio(f"Radio mode: {kind} check finished after {seconds:.0f} s: {len(result.get('chosen') or [])} song(s) "
              f"fit, {len(result.get('not_fitting') or [])} don't; {result.get('examined') or 0} examined from "
              f"{result.get('lists') or 1} candidate list(s); measured: {result.get('checked')}.")
    if result.get("intent"):
        log_radio(f"Radio mode: what the station is about: {result['intent']}")
    for path in result.get("chosen") or []:
        log_radio(f"Radio mode:   fits: {path!r}")
    for entry in result.get("not_fitting") or []:
        log_radio(f"Radio mode:   doesn't fit: {entry.get('label', '')!r}: {entry.get('reason', '')}")


def rejection_settings(state: dict, plugin) -> str:
    """The settings a station's checks judged with; the songs they turned down are remembered only under these."""
    settings = state.get("settings") if isinstance(state.get("settings"), dict) else None
    return (f"openness {plugin.station_setting_index(settings, 'openness')}, "
            f"perspective {plugin.station_setting_index(settings, 'perspective')}")


def rejected_songs(state: dict, plugin) -> set:
    """The songs the playing station's checks turned down (identities); later checks leave them out. Forgotten when
    the station stops, and when its openness or perspective changed since (they might fit now)."""
    if state.get("rejected_with") != rejection_settings(state, plugin):
        return set()
    return set(state.get("rejected") or [])


def remember_rejected(state: dict, plugin, result: dict) -> None:
    settings = rejection_settings(state, plugin)
    rejected = list(state.get("rejected") or []) if state.get("rejected_with") == settings else []
    known = set(rejected)
    for entry in result.get("not_fitting") or []:
        identity = plugin.normalize_track_identity(str(entry.get("path", "")))
        if identity and identity not in known:
            known.add(identity)
            rejected.append(identity)
    state["rejected"] = rejected[-RADIO_MAX_REJECTED:]
    state["rejected_with"] = settings


RADIO_MAX_INTENTS = 40


def station_intents(state: dict) -> dict:
    """What the station's checks stated about the songs they were seeded from, by main.station_intent_key."""
    return dict(state["intents"]) if isinstance(state.get("intents"), dict) else {}


def remember_station_intent(state: dict, plugin, result: dict) -> None:
    """Keep what a check stated (or judged against) about its song, so a later refill from the same song is judged
    against it instead of asking again (roadmap I7): a station that stays close describes its picked song once."""
    intent, song = str(result.get("intent") or "").strip(), str(result.get("reference_song") or "")
    perspective = str(result.get("perspective") or "")
    if not (intent and song and perspective):
        return
    intents = station_intents(state)
    key = plugin.station_intent_key(perspective, song)
    intents.pop(key, None)  # the newest last; the oldest go first
    intents[key] = intent
    while len(intents) > RADIO_MAX_INTENTS:
        intents.pop(next(iter(intents)))
    state["intents"] = intents


def apply_radio_check(state: dict, plugin, position: int) -> None:
    """Apply a finished check to the station it was made for."""
    if radio_check_running() or RADIO_CHECK.get("result") is None:
        return
    kind, result, station = RADIO_CHECK["kind"], RADIO_CHECK["result"], RADIO_CHECK["station"]
    fallback, seed, superseded = RADIO_CHECK["fallback"], RADIO_CHECK["seed"], RADIO_CHECK["superseded"]
    outdated = bool(RADIO_CHECK.get("outdated"))
    RADIO_CHECK.update(thread=None, result=None, fallback=[], seed="", superseded=False, outdated=False)
    log_radio_check_result(kind, result)
    if station != radio_station_id(state):
        log_radio("Radio mode: the check was made for an earlier station; its result is dropped.")
        return  # the station changed meanwhile
    if outdated:  # nor is what it turned down remembered: it judged with the old settings
        if kind == "openers":
            state["next_openers_started"] = False  # chosen again with the new settings
        log_radio(f"Radio mode: the {kind} check was made with the station's old settings; its result is dropped"
                  + (" (the check of the first songs runs again with the new ones)." if kind == "start" else
                     " (the songs for the next start are chosen again with the new ones)." if kind == "openers" else
                     " (a refill with the new settings follows)."))
        return
    if kind == "openers":  # judged against the picked song, not the station's drifted profile: kept apart
        if result.get("error") is not None:
            log_radio(f"Radio mode: choosing the songs for the favourite's next start failed: {result['error']}",
                      xbmc.LOGWARNING)
        elif not result.get("stopped"):
            remember_station_intent(state, plugin, result)
            apply_next_openers_check(state, plugin, result)
        return
    if result.get("error") is None:  # what it turned down stays out of the station's later checks
        remember_rejected(state, plugin, result)
        remember_station_intent(state, plugin, result)
    if superseded:
        log_radio("Radio mode: the check's songs were replaced by unchecked ones meanwhile; only its profile is kept.")
        if result.get("reference"):
            state["reference"] = result["reference"]  # its songs were replaced by the unchecked ones
            add_radio_event(state, "profile", profile=result["reference"])
        return

    error = result.get("error")
    if error is not None:
        log_radio(f"Radio mode: the checks check failed: {error}", xbmc.LOGWARNING)
        if getattr(error, "kind", ""):
            plugin.report_automatic_mix_assist_error(error)
        if kind == "refill" and fallback:  # keep the station going, unchecked
            append_radio_tracks(state, plugin, seed, fallback,
                                event={"kind": "refill_unchecked", "reason": "the AI check failed"})
        return

    if kind == "start":
        apply_radio_start_check(state, plugin, position, result)
        return

    chosen = list(result.get("chosen") or [])
    if result.get("reference"):
        state["reference"] = result["reference"]
    skipped = len(result.get("not_fitting") or [])
    if chosen:
        not_fitting = result.get("not_fitting") or []
        append_radio_tracks(state, plugin, seed, chosen, checked=True, event={
            "kind": "refill", "checked": True, "intent": result.get("intent") or "", "profile": result.get("reference"),
            "skipped_count": skipped, "examined": result.get("examined") or 0, "lists": result.get("lists") or 1,
            "skipped": [{"track": entry.get("label", ""), "reason": entry.get("reason", "")} for entry in not_fitting[:10]]})
        state["refill_seed_offset"] = 0
        log_radio(f"Radio mode: the checks kept {len(chosen)} song(s), skipped {skipped}.")
        return
    remaining = len(state["queue"]) - position - 1 if position >= 0 else len(state["queue"])
    if remaining <= 1 and fallback:
        log_radio("Radio mode: nothing fitted and the station is about to run dry; adding the mix's songs unchecked.")
        append_radio_tracks(state, plugin, seed, fallback, event={
            "kind": "refill_unchecked", "reason": "nothing fitted and the station was about to run dry"})
        return
    # Nothing fitted the song before this refill: next time, seed from an earlier song.
    add_radio_event(state, "nothing_fitted", seed=radio_song_label(state, seed), skipped_count=skipped,
                    intent=result.get("intent") or "")
    state["refill_seed_offset"] = int(state.get("refill_seed_offset") or 0) + 1
    state["next_refill_ts"] = int(time.time()) + RADIO_REFILL_RETRY_SECONDS
    log_radio(f"Radio mode: none of {skipped} song(s) fitted; trying an earlier seed.")


def prune_radio_backlog(state: dict, position: int) -> int:
    """Remove songs played longer ago than the backlog; returns the adjusted playlist position."""
    if position <= RADIO_BACKLOG_SIZE:
        return position
    removed = 0
    for _index in range(position - RADIO_BACKLOG_SIZE):
        try:
            execute_jsonrpc("Playlist.Remove", {"playlistid": 0, "position": 0})
            removed += 1
        except Exception as exc:
            log_radio(f"Radio mode: removing an old playlist entry failed: {exc}")
            break
    if removed:
        state["queue"] = state["queue"][removed:]
        state["current_position"] = max(0, position - removed)
        log_radio(f"Radio mode: removed {removed} old song(s) from the playlist.")
    return position - removed


STATION_ARTWORK_INTERVAL_SECONDS = 20  # a new collage with every song (the playing one top left); not more often
# than this while songs are skipped quickly
STATION_ARTWORK_RETRY_SECONDS = 15  # a collage short of covers is drawn again a few times while the song plays, when
STATION_ARTWORK_RETRIES = 4  # more covers can be read: Kodi caches a cover only once it has shown it, so the playing
# song's is often readable only some seconds after the song started (F55)


def add_to_station_history(state: dict, path: str) -> None:
    """The station's playback history: each song it played, once in a row, the most recent last."""
    history = [str(entry) for entry in state.get("history") or [] if entry]
    if path and (not history or history[-1] != path):
        history.append(path)
    plugin = load_plugin_module()
    state["history"] = history[-plugin.STATION_HISTORY_SIZE:]


def refresh_station_artwork(state: dict) -> bool:
    """Draw the playing station's collages from its playback history when it has grown: until the station has a
    collage with every song, then at most every few minutes; the Radio screen is then redrawn with them. Returns
    whether new ones were drawn."""
    plugin = load_plugin_module()
    if not state.get("history") and state.get("current_song"):
        add_to_station_history(state, str(state["current_song"]))  # the station's first song
    cover, fanart = plugin.station_collage_paths(state)
    if state.get("station_fanart") == fanart:
        return False
    now = int(time.time())
    retry = state.get("station_artwork_tried") == fanart  # drawn for this history, short of covers
    retries = int(state.get("station_artwork_retries") or 0) if retry else 0
    if retry and (retries >= STATION_ARTWORK_RETRIES
                  or now - int(state.get("station_artwork_ts") or 0) < STATION_ARTWORK_RETRY_SECONDS):
        return False
    has_one = bool(state.get("station_fanart")) and int(state.get("station_artwork_station") or 0) == \
        int(state.get("playing_started_ts") or 0)
    if not retry and has_one and now - int(state.get("station_artwork_ts") or 0) < STATION_ARTWORK_INTERVAL_SECONDS:
        return False
    tries = retries + 1 if retry else 0
    more = f"trying again in {STATION_ARTWORK_RETRY_SECONDS} s (Kodi may not have read the playing song's cover yet)" \
        if tries < STATION_ARTWORK_RETRIES else "no more tries until the next song"
    songs = plugin.station_history_files(state)
    covers = plugin.cover_files_for_tracks(songs)
    if retry and len(covers) <= int(state.get("station_artwork_covers") or 0):
        state.update(station_artwork_retries=tries, station_artwork_ts=now)
        log_radio(f"Radio mode: station artwork: still {len(covers)} readable cover(s) of {len(songs)} song(s); "
                  f"{more}.")
        return False
    made = plugin.make_station_collages(state, covers)
    state.update(station_cover=made["cover"], station_fanart=made["fanart"], station_artwork_tried=fanart,
                 station_artwork_ts=now, station_artwork_station=int(state.get("playing_started_ts") or 0),
                 station_artwork_covers=len(covers), station_artwork_retries=tries)
    if not made["fanart"]:
        log_radio(f"Radio mode: station artwork: {len(covers)} readable cover(s) of {len(songs)} song(s): "
                  + ("a cover collage" if made["cover"] else
                     f"too few for a collage (it needs {plugin.collage_minimum('cover')})")
                  + f", the wide background needs {plugin.collage_minimum('fanart')}; {more}.")
    if made["fanart"] or made["cover"]:
        state["ui_refresh_requested"] = True
        if state.get("favourite_id"):  # a favourite keeps its station's most recent artwork
            plugin.save_favourite_artwork(str(state["favourite_id"]), made["cover"], made["fanart"])
        log_radio(f"Radio mode: new station artwork ({os.path.basename(made['fanart'] or made['cover'])}).")
        return True
    return False


def refill_seed_entries(state: dict, checked: bool) -> list[dict]:
    """The songs a refill may be seeded from, the first choice first. Checked (AI Mix Assist): the songs that passed
    a check, the last queued first, then the picked song; songs queued unchecked never seed (one that slipped in
    would take the station's candidates elsewhere). Unchecked: the queued songs, the last first. Songs chosen with
    the station's old settings never seed (they leave once new ones are chosen)."""
    queue = [entry for entry in state.get("queue") or [] if entry.get("file") and not entry.get("outdated")]
    if not checked:
        return list(reversed(queue))
    seed = str(state.get("seed") or "")
    passed = [entry for entry in reversed(queue) if entry.get("checked") and entry["file"] != seed]
    return passed + ([{"file": seed}] if seed else [])


def refill_radio_queue(state: dict, checked: bool = False) -> int:
    """Top up the station with a mix seeded from the last queued song (checked: the last one that passed a
    check, else the picked song). Returns songs added. With checked, the mix's songs go to AI Mix Assist first (in
    the background) and are added when the check is done."""
    plugin = load_plugin_module()
    queue = state["queue"]
    seen_set = set(state.get("seen") or [])
    now = int(time.time())
    new_tracks: list[str] = []
    used_seed = ""
    size = plugin.get_playlist_size()
    offset = int(state.get("refill_seed_offset") or 0) if checked else 0
    settings = state.get("settings") if isinstance(state.get("settings"), dict) else None  # a favourite's own

    server_error = None
    seed_entries = refill_seed_entries(state, checked)[offset:offset + RADIO_REFILL_SEEDS]
    # The sound engine leaves the station's songs out before it chooses: the nearest songs the station hasn't had.
    leave_out = seen_set | rejected_songs(state, plugin)
    # An Epoch station's time: the span its intent states, else the picked song's year +-2.
    years = plugin.station_years(str(state.get("seed") or ""), settings,
                                 str(state.get("intent") or state.get("saved_intent") or ""))
    log_radio(f"Radio mode: refill seeds to try (skipping {offset} earlier choice(s)): "
              f"{[str(entry['file']) for entry in seed_entries]!r}; {len(seen_set)} song(s) seen this session, "
              f"{len(leave_out) - len(seen_set)} more turned down; the mixes leave them out.")
    for entry in seed_entries:
        seed = str(entry["file"])
        try:
            request_size = RADIO_CHECK_SIZE if checked else size
            tracks = plugin.fetch_mix(seed, request_size, plugin.radio_mix_parameters(request_size, settings, years),
                                      leave_out=leave_out)
        except Exception as exc:
            if isinstance(exc, plugin.MusicIPError) and "empty mix" in str(exc):
                log_radio(f"Radio mode: the sound engine returned no songs for {seed!r}.")
                continue  # try the song before it
            log_radio(f"Radio mode: the mix for {seed!r} failed: {exc}", xbmc.LOGWARNING)
            if server_error is None:
                server_error = exc
                continue  # it may be this song: try the one before it, once
            break  # two songs failed: the sound engine itself has a problem
        server_error = None
        used_entry = entry
        new_tracks = []
        for track in tracks:
            identity = plugin.normalize_track_identity(track)
            if identity not in seen_set and identity not in {plugin.normalize_track_identity(t) for t in new_tracks}:
                new_tracks.append(track)
        log_radio(f"Radio mode: the mix for {seed!r} has {len(tracks)} song(s), {len(new_tracks)} of them new to "
                  f"the station.")
        if new_tracks:
            used_seed = seed
            break
        log_radio(f"Radio mode: mix from {seed!r} brought no new songs.")

    if server_error is not None:
        source_outage(state, plugin, server_error)
        return 0
    if int(state.get("musicip_failures") or 0):
        state["musicip_failures"] = 0
        add_radio_event(state, "musicip_back")
        log_radio("Radio mode: mixes can be made again.")
    if not new_tracks:
        state["next_refill_ts"] = now + RADIO_REFILL_RETRY_SECONDS
        state["refill_seed_offset"] = 0
        log_radio(f"Radio mode: no new songs for the station; retrying in {RADIO_REFILL_RETRY_SECONDS} s.")
        return 0

    if checked:
        drifting = plugin.get_radio_drift_half_life(settings) > 0
        reference_song = used_seed if drifting else str(state.get("seed") or used_seed)
        reference = state.get("reference") if isinstance(state.get("reference"), dict) else None
        neighbours = [str(entry["file"]) for entry in queue if not entry.get("outdated")]  # those that stay
        # Songs the station turned down before aren't judged again (the mixes leave them out already).
        rejected = rejected_songs(state, plugin)
        candidates = [track for track in new_tracks if plugin.normalize_track_identity(track) not in rejected]
        batch = plugin.station_batch_size(state)  # songs per checked refill ("Songs per refill")
        fallback = list(new_tracks[:batch])
        seeds = [str(entry["file"]) for entry in refill_seed_entries(state, True)]
        more_seeds = seeds[seeds.index(str(used_entry["file"])) + 1:] if str(used_entry["file"]) in seeds else []
        seen = list(seen_set | rejected)
        intents = station_intents(state)  # a copy: the check runs in another thread
        if len(candidates) < len(new_tracks):
            log_radio(f"Radio mode: {len(new_tracks) - len(candidates)} of the sound engine's suggestions were turned down "
                      f"earlier on this station ({len(rejected)} so far); they aren't checked again.")
        log_radio(f"Radio mode: the checks pick {batch} song(s) from the sound engine's {len(candidates)} "
                 f"suggestion(s) for {used_seed!r} (closest first, checked in groups).")
        start_radio_check(
            state, "refill",
            lambda check: plugin.check_radio_refill(reference_song, candidates, batch, reference, neighbours,
                                                    check=check, settings=settings, more_seeds=more_seeds, seen=seen,
                                                    years=years, intents=intents),
            fallback=fallback, seed=used_seed)
        return 0

    return append_radio_tracks(state, plugin, used_seed, new_tracks, event={"kind": "refill", "checked": False})


def source_outage(state: dict, plugin, error: Exception) -> None:
    """The mixes failed for two songs in a row: wait longer each time (1, 2, 4, 8, then 10 minutes), so a struggling
    server isn't asked every minute; say so once, on the screen and in the station's history."""
    failures = int(state.get("musicip_failures") or 0) + 1
    wait = min(RADIO_OUTAGE_MAX_WAIT_SECONDS, RADIO_REFILL_RETRY_SECONDS * 2 ** (failures - 1))
    state["musicip_failures"] = failures
    state["next_refill_ts"] = int(time.time()) + wait
    state["refill_seed_offset"] = 0
    log_radio(f"Radio mode: no mixes can be made ({error}); trying again in {wait} s.", xbmc.LOGWARNING)
    if failures == 1:
        add_radio_event(state, "musicip_failed", error=str(error))
        try:
            plugin.notify("The sound engine can't make mixes right now. The station plays on and tries again; "
                          "see Settings > Advanced > Status.", xbmcgui.NOTIFICATION_WARNING)
        except Exception:
            pass


def append_radio_tracks(state: dict, plugin, used_seed: str, new_tracks: list[str], event: dict | None = None,
                        checked: bool = False) -> int:
    """Queue songs at the end of the station's playlist; they count as seen for the rest of the session. event
    (with its "kind") is recorded for "Station information", with the seed and the songs added. checked: the songs
    passed AI Mix Assist's check (only those seed later refills). Songs chosen with the station's old settings
    leave first (drop_outdated_songs): these come in their place."""
    seed_label = radio_song_label(state, used_seed)  # before they leave: the seed may be one of them (a fallback)
    drop_outdated_songs(state, plugin)
    queue = state["queue"]
    first_new = len(queue)
    seen = list(state.get("seen") or [])
    # Look songs up in the library: a station's songs are mostly new to the metadata cache (labels need artists).
    metadata_list = plugin.collect_mix_track_metadata(new_tracks, allow_live_lookup=True, include_player_metadata=False)
    playlist = get_music_playlist()
    for track, metadata in zip(new_tracks, metadata_list):
        item = plugin.build_mix_playlist_item(track, metadata, 0)
        playlist.add(track, item)
        queue.append(dict({"file": track, "label": item.getLabel()}, **({"checked": True} if checked else {})))
        seen.append(plugin.normalize_track_identity(track))

    plugin.enqueue_metadata_refresh_for_tracks(new_tracks, metadata_list=metadata_list, reason_context="radio")
    state["seen"] = seen[-RADIO_MAX_SEEN:]
    state["seeds"] = (list(state.get("seeds") or []) + [used_seed])[-50:]
    state["next_refill_ts"] = 0
    if event:
        details = dict(event)
        add_radio_event(state, details.pop("kind"), seed=seed_label,
                        added=[str(entry.get("label") or "") for entry in queue[first_new:]], **details)
    log_radio(f"Radio mode: added {len(new_tracks)} song(s) seeded from {used_seed!r}"
              f"{' (checked)' if checked else ''}; {len(queue)} queued now.")
    for index, entry in enumerate(queue[first_new:], start=first_new):
        log_radio(f"Radio mode:   {index}: {entry.get('label')!r} ({entry['file']!r})")
    return len(new_tracks)


def is_addon_root(folder: str) -> bool:
    """The add-on's first screen (its icons show what Radio and Discovery are doing)."""
    return folder.rstrip("/").rstrip("?").rstrip("/") == f"plugin://{ADDON_ID}"


def refresh_radio_menu_if_visible() -> None:
    state = load_radio_state()
    if not state.get("ui_refresh_requested") or kodi_is_loading_a_list():
        return
    try:
        container_folder = xbmc.getInfoLabel("Container.FolderPath")
    except Exception:
        container_folder = ""
    if not (is_addon_root(container_folder) or
            ADDON_ID in container_folder and "action=radio_mode" in container_folder):
        return
    state["ui_refresh_requested"] = False
    save_radio_state(state)
    try:
        xbmc.executebuiltin("Container.Refresh")  # a refresh keeps the focused item (Container.Update resets it)
    except Exception as exc:
        log_radio(f"Radio mode: could not refresh the Radio screen: {exc}")


PLAYBACK_SEEN = {"key": None}  # what the player did when the service last looked (see playback_key)


def playback_key() -> tuple:
    """What the first screen's entries follow, cheaply: whether audio plays and how long the music playlist is (a
    mix starts or stops). While the radio or Discovery runs, their own redraws follow them (ui_refresh_requested)."""
    if radio_is_active() or load_discovery_state().get("enabled"):
        return ("radio or discovery",)
    try:
        playing = bool(xbmc.Player().isPlayingAudio())
    except Exception:
        playing = False
    return ("player", playing, xbmc.getInfoLabel("Playlist.Length(music)") if playing else "")


def refresh_screens_when_playback_changes() -> None:
    """The first screen shows the playing mix (else Mix mode shows the current mix): redraw whichever of the two is
    visible when a mix starts or stops playing."""
    key = playback_key()
    seen = PLAYBACK_SEEN["key"]
    if seen is None or key == seen:
        PLAYBACK_SEEN["key"] = key
        return
    try:
        container_folder = xbmc.getInfoLabel("Container.FolderPath")
    except Exception:
        container_folder = ""
    visible = is_addon_root(container_folder) or ADDON_ID in container_folder and "action=mix_mode" in container_folder
    if visible and kodi_is_loading_a_list():
        return  # a second later
    PLAYBACK_SEEN["key"] = key
    if not visible:
        return
    try:
        xbmc.executebuiltin("Container.Refresh")  # a refresh keeps the focused item (Container.Update resets it)
        log_general(f"Playback changed ({seen} -> {key}): redrew the visible screen {container_folder!r}.")
    except Exception as exc:
        log_general(f"Playback changed, but the visible screen could not be redrawn: {exc}", xbmc.LOGWARNING)


# --- Recent mixes (roadmap I54): the service follows a playing mix, which has no state of its own ---------------
# What it last saw: the playing song (its file; a new one makes it ask which mix plays), the mix (its file, "" for
# other playback), where the song had got to, when that was last noted in the mix's entry, since when nothing
# plays. Only when the playing song changes does it ask which mix plays (main.match_playing_mix reads the playlist
# and the mixes), so the once-a-second tick stays light.
MIX_PLAYBACK: dict = {"song": "", "cache_path": "", "seconds": 0, "noted_ts": 0, "not_playing_since": 0}


def end_recent_mix(plugin, why: str) -> None:
    """The followed mix stopped playing: kept once more, as it ended, with the last point seen."""
    cache_path = MIX_PLAYBACK["cache_path"]
    if cache_path:
        log_mixing(f"Recent mixes: {os.path.basename(cache_path)!r} stopped playing ({why}) at "
                   f"{path_to_label(MIX_PLAYBACK['song'])!r}, {MIX_PLAYBACK['seconds']} s in.")
        try:
            plugin.remember_mix(cache_path, MIX_PLAYBACK["song"], MIX_PLAYBACK["seconds"], why, final=True)
        except Exception as exc:
            log_mixing(f"Recent mixes: could not keep {cache_path!r} ({why}): {exc}", xbmc.LOGWARNING)
    MIX_PLAYBACK.update(song="", cache_path="", seconds=0, noted_ts=0, not_playing_since=0)


def run_recent_mix_tick() -> None:
    """Follow a playing mix for the recent mixes: keep it with each new song, note its point now and then, and keep
    it as it ended when it stops (after RADIO_STOP_GRACE_SECONDS: songs have short gaps) or other playback (the
    radio, Discovery, another mix, a video, songs that aren't a mix) replaces it."""
    plugin = load_plugin_module()
    now = int(time.time())
    if plugin.recent_mixes_size() <= 0:
        MIX_PLAYBACK.update(song="", cache_path="", seconds=0, noted_ts=0, not_playing_since=0)
        return
    if radio_is_active() or load_discovery_state().get("enabled"):
        end_recent_mix(plugin, "radio" if radio_is_active() else "discovery")
        return
    player = xbmc.Player()
    try:
        playing = bool(player.isPlayingAudio())  # stays True while paused
        video = bool(player.isPlayingVideo())
    except Exception:
        playing, video = False, False
    if not playing:
        if video:
            end_recent_mix(plugin, "other_media")
        elif MIX_PLAYBACK["cache_path"]:
            since = int(MIX_PLAYBACK["not_playing_since"] or 0)
            if since <= 0:
                MIX_PLAYBACK["not_playing_since"] = now
            elif now - since >= RADIO_STOP_GRACE_SECONDS:
                end_recent_mix(plugin, "player_stop")
        else:
            MIX_PLAYBACK["song"] = ""  # a later song, even the same one, is looked at again
        return
    MIX_PLAYBACK["not_playing_since"] = 0
    try:
        song = str(player.getPlayingFile() or "")
        seconds = int(player.getTime() or 0)
    except Exception:
        return
    if not song:
        return
    if song == MIX_PLAYBACK["song"]:
        if MIX_PLAYBACK["cache_path"]:
            MIX_PLAYBACK["seconds"] = seconds
            if now - int(MIX_PLAYBACK["noted_ts"] or 0) >= plugin.RECENT_MIX_NOTE_SECONDS:
                MIX_PLAYBACK["noted_ts"] = now
                plugin.note_mix_point(MIX_PLAYBACK["cache_path"], song, seconds)
        return
    cache_path = plugin.playing_mix_cache_path()
    if MIX_PLAYBACK["cache_path"] and cache_path != MIX_PLAYBACK["cache_path"]:
        end_recent_mix(plugin, "replaced" if cache_path else "other_playback")
    MIX_PLAYBACK.update(song=song, cache_path=cache_path, seconds=seconds, noted_ts=now)
    if not cache_path:
        return
    seconds = seek_to_mix_resume_point(plugin, song, seconds)
    MIX_PLAYBACK["seconds"] = seconds
    plugin.remember_mix(cache_path, song, seconds, "a new song")


def seek_to_mix_resume_point(plugin, song: str, seconds: int) -> int:
    """A mix resumed from the recent mixes begins its song at the point it had reached (StartOffset); when Kodi
    started it from its beginning instead, seek there, once, within the first seconds. Returns the song's point."""
    point = plugin.take_mix_resume_point()
    wanted = int(point.get("seconds") or 0)
    if wanted <= 0:
        return seconds
    key = normalize_discovery_playback_path
    if key(song) != key(str(point.get("song") or "")):
        log_mixing(f"Recent mixes: the resumed mix plays {song!r}, not the song it was resumed at; no seek.")
        return seconds
    waited = int(time.time()) - int(point.get("ts") or 0)
    if waited > plugin.RECENT_RESUME_SEEK_SECONDS:
        log_mixing(f"Recent mixes: the resumed song started {waited} s ago; too late to seek to "
                   f"{plugin.format_song_time(wanted)}.")
        return seconds
    if seconds >= wanted - 5:
        log_mixing(f"Recent mixes: the resumed song began at {plugin.format_song_time(seconds)}, where it had got to.")
        return seconds
    try:
        xbmc.Player().seekTime(float(wanted))
    except Exception as exc:
        log_mixing(f"Recent mixes: could not seek the resumed song to {wanted} s: {exc}", xbmc.LOGWARNING)
        return seconds
    log_mixing(f"Recent mixes: Kodi started the resumed song at {plugin.format_song_time(seconds)}; sought to "
               f"{plugin.format_song_time(wanted)}, where it had got to.")
    return wanted


def reset_radio_mode_on_startup() -> None:
    state = load_radio_state()
    if str(state.get("phase") or "off") == "playing":  # Kodi ended while it played: it can be resumed
        remember_station(state, "startup_reset", final=True)
    if str(state.get("phase") or "off") != "off":
        state.update({"phase": "off", "stopped_ts": int(time.time()), "stop_reason": "startup_reset"})
        save_radio_state(state)
        log_radio("Radio mode: reset at service start.")


def run_consistency_check() -> int:
    """Check all saved mixes for missing files; auto-repair when enabled and safe. Returns inconsistent mixes."""
    plugin = load_plugin_module()
    auto_repair = is_service_auto_repair_enabled()
    cache_paths = plugin.list_saved_mix_cache_paths()
    repaired_tracks = 0
    blocked_labels: list[str] = []
    sources_blocked = False

    checked: list[tuple[str, dict, dict, str]] = []
    for cache_path in cache_paths:
        try:
            consistency = plugin.analyze_mix_consistency(cache_path)
            if str(consistency.get("status") or "") != "inconsistent":
                continue
            meta = plugin.get_saved_mix_metadata(cache_path)
            label = str(meta.get("label") or os.path.basename(cache_path))
            log_checks(f"Consistency check: {label!r} has {consistency.get('missing_files')} missing track(s).")
            checked.append((cache_path, consistency, meta, label))
        except Exception as exc:
            log_checks(f"Consistency check failed for {cache_path!r}: {exc}", xbmc.LOGWARNING)

    newly_found, newly_unscanned = update_missing_file_searches(plugin, checked)

    for cache_path, consistency, meta, label in checked:
        try:
            search = meta.get("missing_file_search")
            readiness = get_repair_readiness_for_consistency(consistency, label, search)
            if auto_repair and readiness.get("status") == "ready":
                repaired = plugin.repair_saved_mix_automatic_only(cache_path)
                repaired_tracks += repaired
                log_checks(f"Consistency check: automatic repair of {label!r} replaced {repaired} track(s).")
                if repaired:
                    meta = plugin.get_saved_mix_metadata(cache_path)
                    readiness = get_repair_readiness_for_consistency(plugin.get_consistency_status(meta), label, search)
            elif auto_repair and readiness.get("status") in ("update_library_before_repair", "update_sources_before_repair"):
                blocked_labels.append(label)
                sources_blocked = sources_blocked or readiness.get("status") == "update_sources_before_repair"

            meta["repair_readiness"] = readiness
            save_json_file(mix_meta_path_from_cache_path(cache_path), meta)
        except Exception as exc:
            log_checks(f"Consistency check failed for {cache_path!r}: {exc}", xbmc.LOGWARNING)

    log_checks(
        f"Consistency check: checked {len(cache_paths)} mix(es), {len(checked)} inconsistent, "
        f"automatic repair {'enabled' if auto_repair else 'disabled'}, repaired {repaired_tracks} track(s)."
    )
    if newly_found:
        notify_missing_files_found_outside_sources(newly_found)
    if newly_unscanned:
        notify_missing_files_found_in_unscanned_sources(newly_unscanned)
    if blocked_labels:
        notify_repair_waiting_for_library(blocked_labels, sources_blocked)
    return len(checked)


def update_missing_file_searches(plugin, checked: list[tuple[str, dict, dict, str]]) -> tuple[list[str], list[str]]:
    """Search the disks for missing files of mixes whose last search is out of date.

    Stores the result in each mix's sidecar (meta["missing_file_search"]) and returns what was not reported
    for those mixes before: locations of missing files found outside the music sources, and never-scanned
    music sources in which missing files were found.
    """
    outdated = [
        entry for entry in checked
        if not plugin.missing_file_search_is_current(entry[2].get("missing_file_search"), entry[1])
    ]
    if not outdated:
        return [], []
    if load_discovery_state().get("enabled") or radio_is_active():
        log_checks("Consistency check: missing-file search postponed while Discovery or Radio mode is active.")
        return [], []

    try:
        sources = plugin.get_music_source_paths()
    except Exception as exc:
        log_checks(f"Consistency check: missing-file search skipped, music sources unreadable: {exc}")
        return [], []

    missing_paths = sorted({
        str(item.get("path") or "")
        for _cache_path, consistency, _meta, _label in outdated
        for item in consistency.get("missing") or []
        if isinstance(item, dict) and item.get("path")
    })
    result = plugin.search_missing_files_outside_sources(missing_paths, sources)
    log_checks(
        f"Consistency check: searched {result['folders_searched']} folder(s) below {result['roots']!r} for "
        f"{len(missing_paths)} missing file(s); found {len(result['found_outside_sources'])} outside the music sources"
        f"{'' if result['complete'] else ' (search stopped at its time limit)'}: "
        f"{sorted(result['found_outside_sources'].values())!r}; found {len(result['found_in_unscanned_sources'])} "
        f"in music sources not scanned into the library {result['unscanned_sources']!r}."
    )

    newly_found: list[str] = []
    newly_unscanned: list[str] = []
    for cache_path, consistency, meta, _label in outdated:
        own_paths = {str(item.get("path") or "") for item in consistency.get("missing") or [] if isinstance(item, dict)}
        found = {old: new for old, new in result["found_outside_sources"].items() if old in own_paths}
        in_unscanned = {old: new for old, new in result["found_in_unscanned_sources"].items() if old in own_paths}
        unscanned = sorted({
            plugin.find_covering_music_source(location, result["unscanned_sources"]) for location in in_unscanned.values()
        })
        previous = meta.get("missing_file_search") if isinstance(meta.get("missing_file_search"), dict) else {}
        reported = set((previous.get("found_outside_sources") or {}).values())
        for location in found.values():
            if location not in reported and location not in newly_found:
                newly_found.append(location)
        for source in unscanned:
            if source not in (previous.get("unscanned_sources") or []) and source not in newly_unscanned:
                newly_unscanned.append(source)
        meta["missing_file_search"] = {
            "checked_ts": result["checked_ts"],
            "signature": str(consistency.get("missing_signature") or ""),
            "roots": result["roots"],
            "found_outside_sources": found,
            "found_in_unscanned_sources": in_unscanned,
            "unscanned_sources": unscanned,
            "complete": result["complete"],
        }
        save_json_file(mix_meta_path_from_cache_path(cache_path), meta)
    return newly_found, newly_unscanned


def notify_missing_files_found_outside_sources(locations: list[str]) -> None:
    # Only informs: whether to add the location to the music sources is the user's decision.
    if len(locations) == 1:
        message = f"Missing file found outside of the music sources: {locations[0]}"
    else:
        message = f"{len(locations)} missing files found outside of the music sources, e.g. {locations[0]}"
    log_checks(f"Consistency check: notifying about missing files outside the music sources: {locations!r}")
    try:
        xbmcgui.Dialog().notification(ADDON.getAddonInfo("name"), message, xbmcgui.NOTIFICATION_INFO)
    except Exception as exc:
        log_checks(f"Could not show notification about missing files outside the music sources: {exc}", xbmc.LOGWARNING)


def notify_missing_files_found_in_unscanned_sources(sources: list[str]) -> None:
    # The question itself is asked in the plugin ("Scan music source before repair"), not from the background.
    if len(sources) == 1:
        message = f"Missing file found in a music source that is not scanned into the library: {sources[0]}"
    else:
        message = f"Missing files found in {len(sources)} music sources that are not scanned into the library."
    log_checks(f"Consistency check: notifying about missing files in unscanned music sources: {sources!r}")
    try:
        xbmcgui.Dialog().notification(ADDON.getAddonInfo("name"), message, xbmcgui.NOTIFICATION_INFO)
    except Exception as exc:
        log_checks(f"Could not show notification about unscanned music sources: {exc}", xbmc.LOGWARNING)


def notify_repair_waiting_for_library(labels: list[str], sources_blocked: bool = False) -> None:
    action = "Check the Kodi music sources" if sources_blocked else "Update the Kodi music library"
    if len(labels) == 1:
        message = f"Mix '{labels[0]}' has missing tracks. {action} to allow automatic repair."
    else:
        message = f"{len(labels)} mixes have missing tracks. {action} to allow automatic repair."
    log_checks(f"Consistency check: notifying that automatic repair is waiting for a library update: {labels!r}")
    try:
        xbmcgui.Dialog().notification(ADDON.getAddonInfo("name"), message, xbmcgui.NOTIFICATION_WARNING)
    except Exception as exc:
        log_checks(f"Could not show repair notification: {exc}", xbmc.LOGWARNING)


def prune_statistics_on_startup() -> None:
    try:
        removed = load_plugin_module().usage_log().prune()
        if removed:
            log_ai(f"Claude statistics: {removed} event(s) older than a year removed.")
    except Exception as exc:
        log_ai(f"Pruning the statistics failed: {exc}", xbmc.LOGWARNING)


def clear_current_mix_on_startup() -> None:
    try:
        removed = load_plugin_module().clear_current_mix_on_startup()
        log_mixing(f"Current mix cleared at service start ({removed} unsaved mix(es) deleted).")
    except Exception as exc:
        log_mixing(f"Clearing the current mix at service start failed: {exc}", xbmc.LOGWARNING)


def reset_discovery_mode_on_startup() -> None:
    state = load_discovery_state()
    now = int(time.time())

    state.update({
        "enabled": False,
        "startup_in_progress": False,
        "stopped_ts": now,
        "stop_reason": "startup_reset",
        "resume_allowed": False,
        "current_started_ts": 0,
        "current_song": "",
        "current_label": "",
        "current_playlist_position": -1,
        "current_offset_seconds": 0,
        "current_duration_seconds": 0,
        "current_seek_confirmed": False,
        "current_startoffset_requested": False,
        "ui_refresh_requested": False,
        "next_requested": False,
        "next_reason": "",
        "pending_player_stop": False,
        "pending_player_stop_reason": "",
        "playlist_change_pending": False,
        "mix_dialog_active": False,
        "mix_dialog_seed": "",
        "mix_dialog_started_ts": 0,
        "mix_dialog_excerpt_seconds": 0,
        "queue": [],
        "last_error": "",
    })

    save_discovery_state(state)

    try:
        get_music_playlist().clear()
        log_discovery_mode("startup reset cleared Kodi music playlist.")
    except Exception as exc:
        log_discovery_mode(f"startup reset could not clear Kodi music playlist: {exc}", xbmc.LOGWARNING)

    log_discovery_mode(
        f"startup reset completed. state_path={discovery_state_path()}"
    )


def metadata_refresh_queue_path() -> str:
    return os.path.join(get_profile_dir(), "metadata_refresh_queue.json")


def track_metadata_cache_db_path() -> str:
    return os.path.join(get_profile_dir(), "track_metadata_cache.db")


def mix_meta_path_from_cache_path(cache_path: str) -> str:
    return f"{cache_path}.json"


def canonical_audio_path(path: str) -> str:
    value = (path or "").strip()
    value = urllib.parse.unquote(value)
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


def path_to_label(path: str) -> str:
    base = os.path.basename(str(path or "").rstrip("/\\"))
    title, _ext = os.path.splitext(base)
    return title if title else base if base else str(path or "")


def split_full_path(path: str) -> tuple[str, str]:
    value = (path or "").strip().rstrip("/\\")
    if not value:
        return "", ""

    slash_pos = max(value.rfind("/"), value.rfind("\\"))
    if slash_pos < 0:
        return value, ""

    return value[slash_pos + 1 :], value[:slash_pos]


def build_path_candidates(directory: str) -> list[str]:
    raw = (directory or "").strip().rstrip("/\\")
    if not raw:
        return []

    candidates: list[str] = []

    def add(candidate: str) -> None:
        candidate = candidate.strip()
        if candidate and candidate not in candidates:
            candidates.append(candidate)

    add(raw)
    normalized = raw.replace("\\", "/")
    add(normalized)

    if "://" in normalized:
        add(normalized + "/")
    else:
        add(raw + os.sep)
        add(normalized + "/")
        if "\\" in raw:
            add(raw + "\\")

    return candidates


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


def first_non_empty_text(value: object) -> str:
    if isinstance(value, list):
        parts = [str(item).strip() for item in value if str(item).strip()]
        return " / ".join(parts)
    return str(value or "").strip()


def normalize_genres(value: object) -> list[str]:
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]

    text_value = str(value or "").strip()
    if not text_value:
        return []

    return [text_value]


def parse_year(value: object) -> int:
    try:
        year = int(value or 0)
    except (TypeError, ValueError):
        return 0

    return year if year > 0 else 0


def parse_duration_seconds(value: object) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def format_decade(year: int) -> str:
    parsed_year = parse_year(year)
    if parsed_year <= 0:
        return ""

    decade_start = (parsed_year // 10) * 10
    return f"{decade_start}s"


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


def get_track_metadata_cache_connection() -> sqlite3.Connection:
    connection = sqlite3.connect(track_metadata_cache_db_path())
    connection.row_factory = sqlite3.Row
    ensure_track_metadata_cache_schema(connection)
    return connection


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
        log_general(f"Background metadata cache write failed for {path!r}: {exc}", xbmc.LOGWARNING)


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


def query_library_songs_by_filename(filename: str) -> list[dict]:
    if not filename:
        return []

    return audio_library_get_songs_with_metadata_properties(
        {
            "filter": {"field": "filename", "operator": "is", "value": filename},
        },
        f"Background filename-only library lookup for {filename!r}",
    )


def query_library_songs_strict(filename: str, directory: str) -> list[dict]:
    if not filename:
        return []

    filters: list[dict] = [
        {"field": "filename", "operator": "is", "value": filename},
    ]

    path_candidates = build_path_candidates(directory)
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
        f"Background strict library lookup for {filename!r}",
    )


def extract_song_metadata(song: dict) -> dict[str, object]:
    artist_value = ""
    for key in ("artist", "displayartist", "albumartist"):
        artist_value = first_non_empty_text(song.get(key))
        if artist_value:
            break

    year_value = parse_year(song.get("year"))

    return {
        "songid": int(song.get("songid") or 0),
        "title": str(song.get("title") or "").strip(),
        "artist": artist_value,
        "album": str(song.get("album") or "").strip(),
        "genre": normalize_genres(song.get("genre")),
        "year": year_value,
        "decade": format_decade(year_value),
        "duration": parse_duration_seconds(song.get("duration")),
        "thumbnail": str(song.get("thumbnail") or "").strip(),
        "fanart": str(song.get("fanart") or "").strip(),
    }


def get_library_track_metadata(path: str) -> dict[str, object]:
    filename, directory = split_full_path(path)
    if not filename:
        return {}

    strict_candidates = query_library_songs_strict(filename, directory)
    matched_song = find_song_by_file_relaxed(strict_candidates, path)
    if matched_song is not None:
        return extract_song_metadata(matched_song)

    if len(strict_candidates) == 1:
        return extract_song_metadata(strict_candidates[0])

    filename_candidates = query_library_songs_by_filename(filename)
    matched_song = find_song_by_file_relaxed(filename_candidates, path)
    if matched_song is not None:
        return extract_song_metadata(matched_song)

    if len(filename_candidates) == 1:
        return extract_song_metadata(filename_candidates[0])

    return {}


def update_mix_sidecar_track_metadata(cache_path: str, path: str, metadata: dict) -> None:
    cache_path = str(cache_path or "").strip()
    if not cache_path:
        return

    key = canonical_audio_path(path)
    if not key:
        return

    sidecar_path = mix_meta_path_from_cache_path(cache_path)
    meta = load_json_file(sidecar_path)
    if not isinstance(meta, dict):
        meta = {}

    track_map = meta.get("track_metadata_by_path")
    if not isinstance(track_map, dict):
        track_map = {}

    track_map[key] = normalize_track_metadata_snapshot(path, metadata)
    meta["track_metadata_by_path"] = track_map
    meta["track_metadata_cached_ts"] = int(time.time())

    try:
        library_ts = int(metadata.get("library_freshest_ts") or 0)
    except Exception:
        library_ts = 0

    if library_ts > 0:
        meta["track_metadata_library_freshest_ts"] = library_ts

    save_json_file(sidecar_path, meta)


def load_metadata_refresh_queue() -> dict:
    payload = load_json_file(metadata_refresh_queue_path())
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


def save_metadata_refresh_queue(entries: list[dict]) -> None:
    save_json_file(
        metadata_refresh_queue_path(),
        {
            "version": 1,
            "updated_ts": int(time.time()),
            "entries": entries,
        },
    )


def get_visible_musicip_mix_context() -> dict:
    try:
        container_folder = xbmc.getInfoLabel("Container.FolderPath") or ""
    except Exception:
        container_folder = ""

    try:
        window_id = xbmcgui.getCurrentWindowId()
    except Exception:
        window_id = 0

    folder_lc = container_folder.casefold()

    is_musicip_view = (
        ADDON_ID in folder_lc
        or f"plugin://{ADDON_ID}" in folder_lc
    )

    is_mix_view = (
        "action=browse_mix" in folder_lc
        or "action=browse_saved_mix" in folder_lc
        or "browse_mix" in folder_lc
        or "browse_saved_mix" in folder_lc
        or "cache_path=" in folder_lc
    )

    is_music_nav = int(window_id or 0) in (10500, 10501, 10502, 10503)

    return {
        "folder": container_folder,
        "window_id": int(window_id or 0),
        "is_musicip_view": is_musicip_view,
        "is_mix_view": is_mix_view,
        "is_music_nav": is_music_nav,
        "is_visible_mix": bool(is_musicip_view and (is_mix_view or is_music_nav)),
    }


def get_visible_selection_token() -> str:
    parts: list[str] = []

    for label in (
        "Container.CurrentItem",
        "ListItem.FileNameAndPath",
        "ListItem.FilenameAndPath",
        "ListItem.Path",
        "ListItem.Label",
    ):
        try:
            value = xbmc.getInfoLabel(label) or ""
        except Exception:
            value = ""
        parts.append(str(value))

    return "|".join(parts)


def mark_metadata_refresh_pending_view_refresh(refreshed_count: int) -> None:
    global METADATA_REFRESH_PENDING_VIEW_REFRESH
    global METADATA_REFRESH_LAST_SELECTION_TOKEN

    if refreshed_count <= 0:
        return

    context = get_visible_musicip_mix_context()
    if not context.get("is_visible_mix"):
        return

    METADATA_REFRESH_PENDING_VIEW_REFRESH = True
    METADATA_REFRESH_LAST_SELECTION_TOKEN = get_visible_selection_token()

    log_general(
        "Background metadata refresh is pending visible presentation "
        f"after selection change; refreshed={refreshed_count}, "
        f"window_id={context.get('window_id')}, folder={context.get('folder')!r}.",
        xbmc.LOGINFO,
    )


def apply_pending_metadata_refresh_on_selection_change() -> None:
    global METADATA_REFRESH_PENDING_VIEW_REFRESH
    global METADATA_REFRESH_LAST_SELECTION_TOKEN
    global METADATA_REFRESH_LAST_REFRESH_TS

    if not METADATA_REFRESH_PENDING_VIEW_REFRESH or kodi_is_loading_a_list():
        return

    context = get_visible_musicip_mix_context()
    if not context.get("is_visible_mix"):
        METADATA_REFRESH_PENDING_VIEW_REFRESH = False
        METADATA_REFRESH_LAST_SELECTION_TOKEN = ""
        return

    current_token = get_visible_selection_token()
    if not current_token or current_token == METADATA_REFRESH_LAST_SELECTION_TOKEN:
        return

    now = int(time.time())
    if METADATA_REFRESH_LAST_REFRESH_TS > 0 and now - METADATA_REFRESH_LAST_REFRESH_TS < METADATA_REFRESH_MIN_REFRESH_GAP_SECONDS:
        return

    folder = str(context.get("folder") or "")

    try:
        if folder:
            xbmc.executebuiltin(f"Container.Update({folder},replace)")
        else:
            xbmc.executebuiltin("Container.Refresh")
        METADATA_REFRESH_LAST_REFRESH_TS = now
        log_general(
            "Background metadata refresh presented updated metadata after selection change.",
            xbmc.LOGINFO,
        )
    except Exception as exc:
        log_general(f"Selection-triggered metadata presentation refresh failed: {exc}", xbmc.LOGWARNING)
        try:
            xbmc.executebuiltin("Container.Refresh")
            METADATA_REFRESH_LAST_REFRESH_TS = now
        except Exception as fallback_exc:
            log_general(f"Fallback selection-triggered Container.Refresh failed: {fallback_exc}", xbmc.LOGWARNING)

    METADATA_REFRESH_PENDING_VIEW_REFRESH = False
    METADATA_REFRESH_LAST_SELECTION_TOKEN = current_token


def refresh_visible_mix_view_if_needed(refreshed_count: int) -> None:
    # In Kodi plugin directory views, list rows cannot be mutated directly after
    # xbmcplugin.endOfDirectory(). Instead of refreshing immediately when the
    # background batch finishes, defer presentation until the user's next
    # selection movement. That avoids surprising list rebuilds while the user is
    # reading the current row, but still presents metadata without navigating out.
    mark_metadata_refresh_pending_view_refresh(refreshed_count)

def run_metadata_refresh_tick(max_items: int = METADATA_REFRESH_BATCH_SIZE) -> int:
    queue = load_metadata_refresh_queue()
    entries = queue.get("entries")
    if not isinstance(entries, list) or not entries:
        return 0

    freshness = get_audio_library_freshness()
    library_freshest_ts = int((freshness or {}).get("freshest_ts") or 0)
    now = int(time.time())

    processed = 0
    refreshed = 0
    remaining: list[dict] = []

    for entry in entries:
        if not isinstance(entry, dict):
            continue

        if processed >= max_items:
            remaining.append(entry)
            continue

        path = str(entry.get("path") or "").strip()
        if not path:
            continue

        processed += 1
        metadata = get_library_track_metadata(path)

        if metadata and track_metadata_snapshot_has_payload(path, metadata):
            snapshot = normalize_track_metadata_snapshot(
                path,
                metadata,
                cached_ts=now,
                library_freshest_ts=library_freshest_ts,
            )
            write_track_metadata_cache(path, snapshot)

            cache_paths = entry.get("cache_paths")
            if isinstance(cache_paths, list):
                for cache_path in cache_paths:
                    update_mix_sidecar_track_metadata(str(cache_path or ""), path, snapshot)

            refreshed += 1
            continue

        attempts = int(entry.get("attempts") or 0) + 1
        if attempts < METADATA_REFRESH_MAX_ATTEMPTS:
            entry["attempts"] = attempts
            entry["last_attempt_ts"] = now
            remaining.append(entry)
        else:
            log_general(f"Background metadata refresh dropped unresolved track after {attempts} attempts: {path}", xbmc.LOGWARNING)

    if processed > 0:
        save_metadata_refresh_queue(remaining)

    if refreshed > 0:
        log_general(f"Background metadata refresh processed={processed}, refreshed={refreshed}, remaining={len(remaining)}.", xbmc.LOGINFO)
        refresh_visible_mix_view_if_needed(refreshed)

    return refreshed


# --- AI Mix Assist ---------------------------------------------------------------------------
# The plugin queues new mixes; the service tidies them up one at a time in a background thread, so the
# service loop (Discovery, Radio, consistency) keeps running while Claude and the sound engine are busy.

MIX_ASSIST_WORKER: threading.Thread | None = None


def run_mix_assist_tick() -> None:
    global MIX_ASSIST_WORKER
    if MIX_ASSIST_WORKER is not None and MIX_ASSIST_WORKER.is_alive():
        return
    plugin = load_plugin_module()
    entry = plugin.pop_mix_assist_request()
    if not entry:
        return
    log_ai(f"Checks: tidying up {entry.get('cache_path')!r} ({entry.get('mode')}).")
    MIX_ASSIST_WORKER = threading.Thread(target=run_mix_assist_request, args=(plugin, entry), daemon=True)
    MIX_ASSIST_WORKER.start()


def run_mix_assist_request(plugin, entry: dict) -> None:
    try:
        plugin.process_mix_assist_request(entry)
    except Exception as exc:
        log_ai(f"Checks: tidying up {entry.get('cache_path')!r} failed: {exc}", xbmc.LOGERROR)


# --- Cover collages for saved mixes: one mix at a time, now and then, so the service loop stays quick ---------

MIX_COLLAGE_INTERVAL_SECONDS = 15
MIX_COLLAGE_STATE = {"last_ts": 0, "tried": {}}  # cache path -> collage path tried (too few covers: not again)


def run_mix_collage_tick() -> str:
    """Draw the collage of one saved mix that has none for its current tracks. Returns its path or ""."""
    now = time.time()
    if now - MIX_COLLAGE_STATE["last_ts"] < MIX_COLLAGE_INTERVAL_SECONDS:
        return ""
    MIX_COLLAGE_STATE["last_ts"] = now
    plugin = load_plugin_module()
    for cache_path in [plugin.get_current_mix_cache_path()] + plugin.list_saved_mix_cache_paths():  # the current
        # mix too: it can play before it is saved
        if not cache_path:
            continue
        try:
            tracks = plugin.load_mix_by_cache_path(cache_path)
            wanted = plugin.mix_collage_path(cache_path, tracks)
            wide = plugin.mix_collage_path(cache_path, tracks, "fanart")
        except Exception:
            continue
        if os.path.isfile(wanted) and os.path.isfile(wide) or MIX_COLLAGE_STATE["tried"].get(cache_path) == wanted:
            continue
        MIX_COLLAGE_STATE["tried"][cache_path] = wanted
        path = plugin.make_mix_collage(cache_path)
        log_mixing(f"Mix cover collage for {cache_path!r}: {path or 'too few covers'}.")
        return path
    return ""


# --- New songs: Kodi's music library scan and the service's start time, for the sound engine's analysis (below).
# MusicIP's library reload used them too; its code is dormant in musicip_dormant.py.

LIBRARY_UPDATE_STARTUP_DELAY_SECONDS = 120  # not while Kodi is still starting
LIBRARY_UPDATE = {"scan_finished": False, "first_tick_ts": 0.0, "resume_checked": False}


# --- The sound engine's analysis: songs new to Kodi's library get
# their sound prints after Kodi's music library scan and every few hours. The
# analysis runs detached at low priority (soundprint.client.start_analysis), also while Radio plays: a song it
# hasn't reached yet is analysed when it is a seed. Not started while one runs. It follows Kodi's process and stops
# after the songs in hand once Kodi has closed; it goes on after Kodi's next start.

SOUNDPRINT_ANALYSIS_INTERVAL_SECONDS = 8 * 3600


def soundprint_analysis_state_path() -> str:
    return os.path.join(get_profile_dir(), "soundprint_analysis.json")


def soundprint_analysis_due(now: float, plugin) -> str:
    """Why the sound engine should analyse new songs now ("" if not): Kodi's music library scan has finished, the
    last analysis stopped when Kodi closed or ended without finishing (killed, the computer switched off; looked at
    once after Kodi's start), or the last start is SOUNDPRINT_ANALYSIS_INTERVAL_SECONDS ago."""
    if not plugin.get_setting_bool("soundprint_auto_analyse", True):
        return ""
    if LIBRARY_UPDATE["scan_finished"]:
        return "after Kodi's library scan"
    if now - LIBRARY_UPDATE["first_tick_ts"] < LIBRARY_UPDATE_STARTUP_DELAY_SECONDS:
        return ""
    if not LIBRARY_UPDATE["resume_checked"]:  # once after Kodi's start, so a failing start isn't tried every second
        LIBRARY_UPDATE["resume_checked"] = True
        data = plugin.soundprint_data()
        last = plugin.soundprint.read_status(data)
        if last.get("state") == "stopped" and last.get("stopped_by") == "kodi_closed":
            return "to go on with the analysis that stopped when Kodi closed"
        if last.get("state") == "running" and not plugin.soundprint.running(data):
            return "to go on with the analysis that ended without finishing"
    record = load_json_file(soundprint_analysis_state_path())
    return "scheduled" if now - int(record.get("last_ts") or 0) >= SOUNDPRINT_ANALYSIS_INTERVAL_SECONDS else ""


def run_library_update_tick() -> bool:
    """New songs for the sound engine: its analysis, when one is due. True if one began."""
    plugin = load_plugin_module()
    now = time.time()
    if not LIBRARY_UPDATE["first_tick_ts"]:
        LIBRARY_UPDATE["first_tick_ts"] = now
    reason = soundprint_analysis_due(now, plugin)
    if not reason:
        return False
    LIBRARY_UPDATE["scan_finished"] = False
    save_json_file(soundprint_analysis_state_path(), {"last_ts": int(now), "reason": reason})
    return plugin.start_soundprint_analysis(reason, quiet=True)


def reload_settings() -> None:
    """Read the add-on's settings again. Kodi gives every xbmcaddon.Addon its own copy of the settings, read when it
    is made, so the service's copies (its own, the plugin module's and the logging switches') are made anew when the
    settings change; otherwise the service keeps the values it started with (F39)."""
    global ADDON
    plugin = load_plugin_module()
    ADDON = xbmcaddon.Addon()
    plugin.ADDON = xbmcaddon.Addon()
    logs.ADDON = xbmcaddon.Addon(logs.ADDON_ID)
    log_general(f"Settings changed: the service reads them again. Mixing: size {plugin.get_playlist_size()}, variety "
                f"{plugin.get_mix_variety()}, no artist repeat within {plugin.get_mix_reject_size()}; Radio: variety "
                f"{plugin.get_radio_variety()}, no artist repeat within {plugin.get_radio_reject_size()}, "
                f"{plugin.get_radio_batch_size()} songs per refill (a playing station follows these at once). "
                f"Logging: {logs.describe_switches()}.", always=True)


# Radio's own settings, until 2026-10-29 shared with Mixing and Discovery mode: copied over once from those, so a
# station plays on as before. A Radio value the listener has set already (not marked as Kodi's default) is kept.
RADIO_SETTINGS_FROM = {"radio_variety": "mix_variety", "radio_reject_size": "mix_reject_size",
                       "radio_name_stations": "mix_assist_name_mixes", "radio_excerpt_seconds": "discovery_excerpt_seconds",
                       "radio_offset_percent": "discovery_offset_percent"}
RADIO_SETTINGS_MIGRATED_MARKER = "radio_settings_migrated"


# --- The data of the add-on's former ID (plugin.audio.musicip until 2026-10-29, when it was renamed Incipit):
# taken over once, at the first start under the new ID. Copied, not moved: the old folder stays as a backup until
# the listener deletes it. Kodi keeps the add-on's settings in memory, so they are set one by one, not copied.
OLD_ADDON_ID = "plugin.audio.musicip"
TAKEN_OVER_MARKER = "taken_over_from_musicip"
OLD_KEYMAP_FILENAME = "musicip_mix_editing.xml"
# a path into the old data folder inside a JSON file: addon_data, a separator (JSON doubles the backslash), the ID
OLD_DATA_PATH = re.compile(r"(addon_data(?:\\\\|\\|/))" + re.escape(OLD_ADDON_ID) + r"(?=\\|/)")


def declared_settings() -> set:
    """The ids of the settings this version declares (resources/settings.xml); empty when it can't be read."""
    try:
        path = os.path.join(xbmcvfs.translatePath(ADDON.getAddonInfo("path")), "resources", "settings.xml")
        return {node.get("id") for node in ElementTree.parse(path).getroot().iter("setting")}
    except (OSError, ElementTree.ParseError):
        return set()


def take_over_old_data() -> dict:
    """Once: the former ID's data folder (settings, mixes, favourites, ratings, the sound engine's prints and its
    environment) into this add-on's; the paths into the old folder in its JSON files rewritten; the old keyboard
    shortcuts removed. Returns what was done ({} when there was nothing to take over or it was done before)."""
    profile = get_profile_dir()
    old = xbmcvfs.translatePath(f"special://profile/addon_data/{OLD_ADDON_ID}/")
    if os.path.exists(os.path.join(profile, TAKEN_OVER_MARKER)) or not os.path.isdir(old) \
            or os.path.normcase(os.path.abspath(old)) == os.path.normcase(os.path.abspath(profile)):
        return {}
    started = time.time()
    log_general(f"Taking over the data of {OLD_ADDON_ID} ({old}) into {profile} (copied; the old folder stays).",
                always=True)
    copied, failed = 0, []
    for root, _dirs, files in os.walk(old):
        relative = os.path.relpath(root, old)
        target = profile if relative == "." else os.path.join(profile, relative)
        os.makedirs(target, exist_ok=True)
        for name in files:
            if relative == "." and name == "settings.xml":
                continue
            try:
                shutil.copy2(os.path.join(root, name), os.path.join(target, name))
                copied += 1
            except OSError as exc:
                failed.append(f"{os.path.join(relative, name)}: {exc}")
    rewritten = []
    for root, _dirs, files in os.walk(profile):
        for name in files:
            if not name.lower().endswith(".json"):
                continue
            path = os.path.join(root, name)
            try:
                with open(path, encoding="utf-8") as handle:
                    text = handle.read()
            except (OSError, UnicodeDecodeError):
                continue
            changed = OLD_DATA_PATH.sub(lambda match: match.group(1) + ADDON_ID, text)
            if changed != text:
                with open(path, "w", encoding="utf-8") as handle:
                    handle.write(changed)
                rewritten.append(os.path.relpath(path, profile))
    declared, settings = declared_settings(), {}
    try:
        for node in ElementTree.parse(os.path.join(old, "settings.xml")).getroot().iter("setting"):
            key = node.get("id")
            if node.get("default") != "true" and (not declared or key in declared):
                ADDON.setSetting(key, node.text or "")
                settings[key] = node.text or ""
    except (OSError, ElementTree.ParseError) as exc:
        log_general(f"The old settings could not be read ({exc}); the settings start from their defaults.",
                    xbmc.LOGWARNING, always=True)
    keymap = os.path.join(get_kodi_user_keymap_dir(), OLD_KEYMAP_FILENAME)
    keymap_removed = False
    if os.path.isfile(keymap):
        try:
            os.remove(keymap)
            keymap_removed = True
        except OSError as exc:
            log_general(f"The old keyboard shortcuts {keymap} could not be removed: {exc}", xbmc.LOGWARNING, always=True)
    mark_migrated(TAKEN_OVER_MARKER)
    log_general(f"Took over the data of {OLD_ADDON_ID} in {time.time() - started:.0f} s: {copied} file(s) copied"
                + (f", {len(failed)} could not be copied: {failed}" if failed else "")
                + f"; paths rewritten in {len(rewritten)} JSON file(s): {rewritten}; {len(settings)} setting(s) set: "
                + ", ".join(f"{key} = {value!r}" for key, value in settings.items())
                + f"; the old keyboard shortcuts {'removed' if keymap_removed else 'were not there'}. The old folder "
                f"{old} stays as a backup.", always=True)
    try:
        xbmcgui.Dialog().notification(ADDON.getAddonInfo("name") or "Incipit",
                                      "Your MusicIP data is taken over. Run Settings > Advanced > Set up the sound "
                                      "engine once.", xbmcgui.NOTIFICATION_INFO, 10000)
    except Exception:
        pass
    return {"copied": copied, "failed": failed, "rewritten": rewritten, "settings": settings,
            "keymap_removed": keymap_removed}


def stored_settings() -> dict:
    """The add-on's settings as Kodi stored them: {setting: (value, whether it is Kodi's default)}."""
    try:
        root = ElementTree.parse(os.path.join(get_profile_dir(), "settings.xml")).getroot()
    except (OSError, ElementTree.ParseError):
        return {}
    return {node.get("id"): (node.text or "", node.get("default") == "true") for node in root.iter("setting")}


def mark_migrated(marker: str) -> None:
    try:
        with open(os.path.join(get_profile_dir(), marker), "w", encoding="utf-8") as handle:
            handle.write("1\n")
    except OSError:
        pass


def migrate_radio_settings() -> dict:
    """Once: Radio's own settings from the shared ones they replace. Returns {setting: value} copied."""
    if os.path.exists(os.path.join(get_profile_dir(), RADIO_SETTINGS_MIGRATED_MARKER)):
        return {}
    stored = stored_settings()
    copied = {}
    for setting, source in RADIO_SETTINGS_FROM.items():
        value, is_default = stored.get(source, ("", True))
        own = stored.get(setting)
        if is_default or (own is not None and not own[1]):
            continue  # the shared value was never changed, or Radio has its own already
        ADDON.setSetting(setting, value)
        copied[setting] = value
    mark_migrated(RADIO_SETTINGS_MIGRATED_MARKER)
    log_general("Radio's own settings: " + (", ".join(f"{key} = {value!r} (from {RADIO_SETTINGS_FROM[key]})"
                                                      for key, value in copied.items()) or "nothing to copy")
                + ".", always=bool(copied))
    return copied


# "Accept borderline" (Intent), until 2026-10-29 part of the openness level Adventurous: on once where that level
# was chosen, so such mixes and stations go on taking the songs the AI calls borderline.
BORDERLINE_FROM = {"mix_intent_borderline": "mix_assist_mix_strictness",
                   "radio_intent_borderline": "mix_assist_station_strictness"}
BORDERLINE_MIGRATED_MARKER = "intent_borderline_migrated"
ADVENTUROUS = "4"


def migrate_intent_borderline() -> dict:
    """Once: "Accept borderline" on where Character's level was Adventurous. Returns {setting: "true"} set."""
    if os.path.exists(os.path.join(get_profile_dir(), BORDERLINE_MIGRATED_MARKER)):
        return {}
    stored = stored_settings()
    turned_on = {}
    for setting, source in BORDERLINE_FROM.items():
        value, is_default = stored.get(source, ("", True))
        if not is_default and value.strip() == ADVENTUROUS:
            ADDON.setSettingBool(setting, True)
            turned_on[setting] = "true"
    mark_migrated(BORDERLINE_MIGRATED_MARKER)
    if turned_on:
        log_general("Intent's \"Accept borderline\" turned on where the openness was Adventurous: "
                    + ", ".join(turned_on) + ".", always=True)
    return turned_on


EXCERPT_SETTINGS = ("discovery_excerpt_seconds", "radio_excerpt_seconds")


def migrate_excerpt_steps() -> dict:
    """An excerpt length set before the lengths became steps (5 to 60 seconds, 2026-11-12) becomes the nearest step,
    so the settings show what plays (20 becomes 21). Returns {setting: new value}."""
    plugin = load_plugin_module()
    stored = stored_settings()
    changed = {}
    for setting in EXCERPT_SETTINGS:
        value, is_default = stored.get(setting, ("", True))
        if is_default or not value.strip():
            continue
        step = plugin.excerpt_step(value.strip())
        if value.strip() != str(step):
            ADDON.setSetting(setting, str(step))
            changed[setting] = str(step)
    if changed:
        log_general("Excerpt lengths moved to the nearest step: "
                    + ", ".join(f"{setting} {stored[setting][0]!r} -> {step}" for setting, step in changed.items())
                    + ".", always=True)
    return changed


# Radio's "Vary a favourite's first song", until 2026-11-29 a toggle, now a list (0 Off, 1 Narrow, 2 Broad). Kodi
# can't read the toggle's true or false as a number: it warns at every read and uses Narrow, so an Off is lost (F63).
VARY_OPENER_SETTING = "radio_vary_opener"
VARY_OPENER_FROM_TOGGLE = {"false": "0", "true": "1"}  # off: Off; on: Narrow, the 2 songs it opened with until then


def migrate_vary_opener() -> dict:
    """Radio's "Vary a favourite's first song" stored as the old toggle becomes the list's value: false Off, true
    Narrow. Returns {setting: new value}; nothing once it is a number."""
    value, is_default = stored_settings().get(VARY_OPENER_SETTING, ("", True))
    level = VARY_OPENER_FROM_TOGGLE.get(value.strip().lower())
    if level is None:
        return {}
    ADDON.setSetting(VARY_OPENER_SETTING, level)
    plugin = load_plugin_module()
    log_general(f"Radio's \"Vary a favourite's first song\" was the old toggle ({value.strip()!r}"
                + (", Kodi's default" if is_default else "") + f"); now {plugin.OPENER_LEVELS[int(level)]} ({level}), "
                "so Kodi reads it again (F63).", always=True)
    return {VARY_OPENER_SETTING: level}


def announce_sound_engine_readiness() -> str:
    """At the start: when the sound engine can't make mixes yet, say so and where to set it up. Returns why ("" when
    it is ready)."""
    plugin = load_plugin_module()
    reason = plugin.soundprint.not_ready(plugin.soundprint_data())
    if reason:
        log_general(f"The sound engine can't make mixes yet: {reason}", xbmc.LOGWARNING, always=True)
        try:
            plugin.notify(f"{reason} {plugin.SOUND_ENGINE_SETUP_HINT}", xbmcgui.NOTIFICATION_WARNING)
        except Exception:
            pass
    return reason


class ServiceMonitor(xbmc.Monitor):
    def onScanFinished(self, library: str) -> None:
        if library == "music":  # new songs in Kodi's library: the sound engine should know them too
            LIBRARY_UPDATE["scan_finished"] = True

    def onSettingsChanged(self) -> None:
        reload_settings()


def main() -> None:
    monitor = ServiceMonitor()
    playback_monitor = DiscoveryPlaybackMonitor()
    playback_screen = PlaybackScreen(load_plugin_module)
    last_run_ts = 0
    last_metadata_refresh_ts = 0
    song_cache: list[dict] = []

    take_over_old_data()  # first: the migrations below read the settings it sets
    migrated = logs.migrate_old_switches()
    migrate_radio_settings()
    migrate_intent_borderline()
    migrate_excerpt_steps()
    migrate_vary_opener()
    ensure_musicip_keymap_installed()

    log_general(
        f"Incipit service started. "
        f"version={ADDON.getAddonInfo('version')}, "
        f"profile={get_profile_dir()}, "
        f"discovery_state={discovery_state_path()}, "
        f"consistency_enabled={is_consistency_service_enabled()}, "
        f"interval={get_check_interval_seconds()} seconds, "
        f"logging: {logs.describe_switches()}"
        + (" (turned on from the old extended logging switches)." if migrated else "."),
        xbmc.LOGINFO,
        always=True,
    )

    reset_discovery_mode_on_startup()
    announce_sound_engine_readiness()
    clear_current_mix_on_startup()
    prune_statistics_on_startup()
    reset_radio_mode_on_startup()

    while not monitor.abortRequested():
        try:
            apply_pending_metadata_refresh_on_selection_change()
            refresh_discovery_menu_if_visible()
            song_cache = run_discovery_tick(song_cache)
        except Exception as exc:
            log_discovery(f"Discovery mode tick failed: {exc}", xbmc.LOGERROR)

        try:
            run_radio_tick()
            refresh_radio_menu_if_visible()
        except Exception as exc:
            log_radio(f"Radio mode tick failed: {exc}", xbmc.LOGERROR)

        try:
            run_recent_mix_tick()
        except Exception as exc:
            log_mixing(f"Recent mixes tick failed: {exc}", xbmc.LOGERROR)

        try:
            refresh_screens_when_playback_changes()
        except Exception as exc:
            log_general(f"Following the playback on the first screen failed: {exc}", xbmc.LOGERROR)

        try:
            playback_screen.tick()
        except Exception as exc:
            log_screen(f"Playback screen tick failed: {exc}", xbmc.LOGERROR)

        try:
            run_mix_assist_tick()
        except Exception as exc:
            log_ai(f"the checks tick failed: {exc}", xbmc.LOGERROR)

        try:
            run_mix_collage_tick()
        except Exception as exc:
            log_mixing(f"Mix cover collage tick failed: {exc}", xbmc.LOGERROR)

        try:
            run_library_update_tick()
        except Exception as exc:
            log_general(f"Library update tick (sound engine analysis) failed: {exc}", xbmc.LOGERROR)

        now_for_metadata = int(time.time())
        if last_metadata_refresh_ts <= 0 or now_for_metadata - last_metadata_refresh_ts >= METADATA_REFRESH_INTERVAL_SECONDS:
            try:
                run_metadata_refresh_tick()
            except Exception as exc:
                log_general(f"Background metadata refresh tick failed: {exc}", xbmc.LOGERROR)
            last_metadata_refresh_ts = now_for_metadata

        if is_consistency_service_enabled():
            now = int(time.time())
            interval = get_check_interval_seconds()

            if last_run_ts <= 0 or now - last_run_ts >= interval:
                run_consistency_check()
                last_run_ts = now
        else:
            log_checks("Consistency service is disabled in settings.")

        if monitor.waitForAbort(1):
            break

    try:  # Kodi closes while a mix plays: it is kept where it was
        end_recent_mix(load_plugin_module(), "kodi_exit")
    except Exception as exc:
        log_mixing(f"Recent mixes: could not keep the playing mix at Kodi's end: {exc}", xbmc.LOGWARNING)

    try:
        playback_screen.remove()
    except Exception:
        pass

    try:
        state = load_discovery_state()
        if state.get("enabled"):
            stop_discovery_playback(state)
    except Exception:
        pass

    log_general("Incipit service stopped.")


if __name__ == "__main__":
    main()
