# -*- coding: utf-8 -*-
"""Kodi context menu entry for starting Incipit radio from a song (any song Kodi shows; roadmap I56), or from an
album, an artist or a genre (from the song most typical of it by sound; roadmap I57)."""

from __future__ import annotations

from urllib.parse import urlencode

import xbmc
import xbmcgui

from context_mix import (ADDON_ID, MusicIPContextError, build_collection_url, get_context_collection,
                         get_context_seed_song, log, notify)


def build_radio_url(seed: str) -> str:
    query = urlencode({
        "action": "radio_start_seed",
        "seed": seed,
    })
    return f"plugin://{ADDON_ID}/?{query}"


def start_radio(seed: str) -> None:
    # Run as an action, not a folder: the radio starts and the current view stays.
    xbmc.executebuiltin(f"RunPlugin({build_radio_url(seed)})")


def main() -> None:
    try:
        kind, dbid, name = get_context_collection()
        if kind:
            url = build_collection_url("radio_start_collection", kind, dbid, name)
            xbmc.executebuiltin(f"RunPlugin({url})")
            return
        start_radio(get_context_seed_song())
    except MusicIPContextError as exc:
        notify(str(exc), xbmcgui.NOTIFICATION_ERROR)
        log(str(exc), xbmc.LOGERROR)
    except Exception as exc:  # pragma: no cover - defensive logging in Kodi runtime
        notify(str(exc), xbmcgui.NOTIFICATION_ERROR)
        log(f"Unhandled context item error: {exc}", xbmc.LOGERROR)


if __name__ == "__main__":
    main()
