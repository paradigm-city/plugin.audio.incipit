# -*- coding: utf-8 -*-
"""Kodi context menu entry for creating an Incipit mix from a song (any song Kodi shows: the library's, the add-on's
own, Now playing's, a file outside the library; roadmap I56), or from an album, an artist or a genre (from the song
most typical of it by sound; roadmap I57)."""

from __future__ import annotations

import sys
from urllib.parse import parse_qsl, urlencode

import xbmc
import xbmcaddon
import xbmcgui

from logs import ADDON_ID


ADDON = xbmcaddon.Addon(ADDON_ID)


class MusicIPContextError(Exception):
    """Raised for user-facing context menu failures."""


def log(message: str, level: int = xbmc.LOGINFO) -> None:
    xbmc.log(f"[{ADDON_ID}] {message}", level)


def notify(message: str, level=xbmcgui.NOTIFICATION_INFO) -> None:
    xbmcgui.Dialog().notification(ADDON.getAddonInfo("name"), message, level)


def get_setting(name: str, default: str = "") -> str:
    try:
        value = ADDON.getSetting(name)
        return value if value != "" else default
    except Exception:
        return default


def get_setting_int(name: str, default: int) -> int:
    raw = get_setting(name, str(default))
    try:
        return int(raw)
    except (TypeError, ValueError):
        return default


def get_playlist_size() -> int:
    size = get_setting_int("playlist_size", 20)
    return max(1, size)


COLLECTIONS = ("album", "artist", "genre")  # Kodi's DBTYPE of what a mix or a station can come from besides a song


def song_file(url: str) -> str:
    """The song's file: the add-on's own entries (plugin://...?action=play_track&path=..., which Kodi queues from a
    mix's listing) name it in their query."""
    url = (url or "").strip()
    if url.startswith(f"plugin://{ADDON_ID}/") and "?" in url:
        query = dict(parse_qsl(url.split("?", 1)[1]))
        if query.get("action") == "play_track":
            return query.get("path", "").strip()
    return url


def get_context_seed_song() -> str:
    list_item = getattr(sys, "listitem", None)
    if list_item is None:
        raise MusicIPContextError("Kodi did not provide the selected list item.")

    try:
        music_tag = list_item.getMusicInfoTag()
        seed_song = (music_tag.getURL() or "").strip()
    except Exception as exc:
        raise MusicIPContextError("Kodi did not provide a valid song URL for the selected item.") from exc
    if not seed_song:  # a song outside the library, or a playlist entry: its path
        try:
            seed_song = (list_item.getPath() or "").strip()
        except Exception:
            seed_song = ""
    seed_song = song_file(seed_song)

    if not seed_song or seed_song.startswith(("plugin://", "musicdb://", "library://")):
        raise MusicIPContextError("The selected music item does not provide a usable song URL.")

    return seed_song


def get_context_collection() -> tuple:
    """(kind, Kodi's id, name) of the selected album, artist or genre; ("", 0, "") for anything else (a song)."""
    list_item = getattr(sys, "listitem", None)
    kind, dbid = "", 0
    try:
        music_tag = list_item.getMusicInfoTag()
        kind = (music_tag.getMediaType() or "").strip().lower()
        dbid = int(music_tag.getDbId() or 0) if hasattr(music_tag, "getDbId") else 0
    except Exception:
        kind = ""
    if not kind:
        kind = (xbmc.getInfoLabel("ListItem.DBTYPE") or "").strip().lower()
    if kind not in COLLECTIONS:
        return "", 0, ""
    if dbid <= 0:
        try:
            dbid = int(xbmc.getInfoLabel("ListItem.DBID") or 0)
        except ValueError:
            dbid = 0
    try:
        name = (list_item.getLabel() or "").strip()
    except Exception:
        name = ""
    return kind, dbid, name


def build_collection_url(action: str, kind: str, dbid: int, name: str, **extra: str) -> str:
    return f"plugin://{ADDON_ID}/?{urlencode(dict(action=action, kind=kind, id=str(dbid), name=name, **extra))}"


def build_browse_url(seed: str, size: int) -> str:
    query = urlencode({
        "action": "browse_mix",
        "seed": seed,
        "size": str(size),
    })
    return f"plugin://{ADDON_ID}/?{query}"


def open_mix(seed: str, size: int) -> None:
    url = build_browse_url(seed, size)
    xbmc.executebuiltin(f"ActivateWindow(Music,{url},return)")


def main() -> None:
    try:
        kind, dbid, name = get_context_collection()
        if kind:  # the mix of its most typical song, chosen by the add-on (it shows a progress bar), then opened
            url = build_collection_url("mix_from_collection", kind, dbid, name, size=str(get_playlist_size()))
            xbmc.executebuiltin(f"RunPlugin({url})")
            return
        seed_song = get_context_seed_song()
        open_mix(seed_song, get_playlist_size())
    except MusicIPContextError as exc:
        notify(str(exc), xbmcgui.NOTIFICATION_ERROR)
        log(str(exc), xbmc.LOGERROR)
    except Exception as exc:  # pragma: no cover - defensive logging in Kodi runtime
        notify(str(exc), xbmcgui.NOTIFICATION_ERROR)
        log(f"Unhandled context item error: {exc}", xbmc.LOGERROR)


if __name__ == "__main__":
    main()
