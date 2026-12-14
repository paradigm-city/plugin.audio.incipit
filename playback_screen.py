"""The playback screen (roadmap I36, prototype): while a station or a mix plays, two windows over Kodi's full-screen
music screen, where the listener's visualisation runs and the skin shows the song.

A Python add-on can't be a visualisation (those are compiled add-ons), so the service lays its own controls onto
that window (Window(12006).addControls): unlike a dialog they take no keys, so the OSD, skip and pause work as
always. Each window shows one page at a time and turns to the next in place (a fade; dots tell which page):

- "On air", above: what is played. The song, why it is here (what the checks know of it), the station or mix, its
  sound, what comes next. A new song starts it again with the song; then it turns every UPPER_SECONDS (a setting).
- "Context", below: beyond what is played, slower (LOWER_SECONDS, a setting) and never at the same moment as the one
  above.
  The artist's and the album's description from Kodi's library, a long one scrolling within the page's time, only a
  very long one in parts at its paragraphs (a new song turns the window to a new artist, a few seconds after the one
  above); for an album Kodi's library has no
  description of, a note Claude writes from the web, once per album (AlbumNotes); the music's background, era and
  scene, written by Claude when the screen is first shown for a station or mix (the listener's choice: only when it
  is looked at) and kept with it; how the station came about and moved; its
  refills; a mix's history.

Nothing about what the listener won't hear: no songs the checks turned down or took out (the listener, 2026-11-06).

Settings > Screen, everything of the screen: on or off ("playback_screen"), how long a page stays above and below
("playback_screen_upper_seconds", "playback_screen_lower_seconds"), how opaque the windows are, so that Kodi's
full-screen artwork or visualisation shows through ("playback_screen_opacity"), how opaque their text and the
artwork above are ("playback_screen_content_opacity"), how a page turns ("playback_screen_page_turn":
none, fade in, crossfade, rise, staggered, rise with the edge sweeping, crossfade with a slow zoom), what the
window's colour does then ("playback_screen_colour_turn": none, a wash of the highlight colour, the artwork's colour,
a glow, a sheen, a breathing edge) and in how long ("playback_screen_transition"), and whether albums are looked up
on the web ("playback_screen_album_web"). The windows' card stays while a page turns; only what is on it changes.
"""

from __future__ import annotations

import json
import colorsys
import os
import random
import re
import threading
import time
from collections import namedtuple
from urllib.parse import unquote

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs

import discogs
from logs import log_ai, log_screen

VISUALISATION_WINDOW = 12006  # Kodi's full-screen music screen (WINDOW_VISUALISATION)
UPPER_SECONDS, LOWER_SECONDS = 15, 60  # how long a page stays by default (Settings > Screen: PlaybackScreen.pace)
QUIET_SECONDS = 5  # the windows don't change within this time of each other
LOWER_JITTER = 2.0  # each page below stays up to this much longer, at random: the windows never fall into step
UPPER_ORDER = ("song", "judgement", "source", "sound", "up_next")
LOWER_ORDER = ("artist", "album", "background", "era", "scene", "journey", "refills", "history")

# The look, in the skin's coordinates (1920 x 1080 for most skins; the column is laid out from the window's width).
COLUMN_WIDTH, MARGIN, TOP, GAP, PAD = 600, 60, 130, 18, 28  # TOP: below the clock most skins show
HERO_HEIGHT = 200
FONTS = {"kicker": "font10", "title": "font45", "body": "font12", "meta": "font10", "small": "font14"}
LINE = {"kicker": 34, "title": 58, "body": 36, "meta": 32, "small": 44}  # line heights of those fonts
TITLE_CHARS, SMALL_CHARS, BODY_CHARS = 32, 44, 60  # about as many characters as fit a line (measured on Arctic Fuse)
UPPER_BODY_LINES, LOWER_BODY_LINES = 4, 3
CARD_RGB, OPACITY = "101318", 90  # the windows' colour, and how opaque they are by default (Settings > Screen)
CONTENT_OPACITY = 100  # how opaque their text and the artwork above are by default (Settings > Screen): of each
# colour's own alpha
TEXT, TEXT_BODY, TEXT_META = "FFFFFFFF", "E0FFFFFF", "99FFFFFF"
XBFONT_RIGHT = 0x00000001  # a label's text right-aligned (Kodi's guilib/GUIFont.h)
DOT, DOT_STEP = 12, 22  # the page dots: size and distance
DOT_STEP_TIGHT = 16  # many pages: the dots move closer; more than fit even so, a counter ("3 / 20") instead
KICKER_CHAR = 14  # about how wide a character of the kicker is (bold capitals): the dots stay right of it
# A text longer than the window below scrolls (Kodi's text box scrolls itself) instead of being cut into many pages:
# it stands still a moment, moves up a line at a time, and its end stays a moment before the page turns. Only a text
# too long to scroll by within a page's time (Settings > Screen) comes in parts, each scrolled by within that time.
# Measured by the listener (2026-12-13): 4 lines read 6 times over in 15 s, about 0.6 s a line; a line a second at the
# fastest leaves room. The pause before the text moves is about the time to read the lines first shown.
SCROLL_DELAY, SCROLL_END = 3, 2  # seconds: before the text moves, and its end before the page turns
SCROLL_LINE_FAST, SCROLL_LINE_SLOW = 1.0, 2.0  # seconds a line takes at the fastest and the slowest
WRAP_CHARS = BODY_CHARS - 6  # a scrolled text's lines counted on the safe side (Kodi wraps at words)

MEDIA = os.path.join(xbmcaddon.Addon().getAddonInfo("path"), "resources", "skins", "Default", "media")
WHITE = os.path.join(MEDIA, "musicip-white.png")
DOT_IMAGE = os.path.join(MEDIA, "incipit-dot.png")  # tools/make_dot.py
GLOW_IMAGE = os.path.join(MEDIA, "incipit-glow.png")  # tools/make_glow.py
SHEEN_IMAGE = os.path.join(MEDIA, "incipit-sheen.png")  # tools/make_glow.py

# How a page turns (Settings > Screen; the listener chose them from samples, 2026-12-13). Kodi can't blend one colour
# into another: every effect is a layer that fades, slides or zooms.
PAGE_TURNS = ("none", "fade", "crossfade", "rise", "stagger", "sweep", "zoom")  # the setting's options, in order
COLOUR_TURNS = ("none", "wash", "artwork", "glow", "sheen", "breathe")  # the same
TURN_NAMES = {"none": "no animation", "fade": "fade in", "crossfade": "crossfade", "rise": "fade with a short rise",
              "stagger": "staggered reveal", "sweep": "rise with accent sweep", "zoom": "crossfade with slow zoom",
              "wash": "highlight wash", "artwork": "the artwork's colour", "glow": "gradient fill with a glow",
              "sheen": "sheen", "breathe": "breathing edge"}
PAGE_TURN, COLOUR_TURN, TRANSITION = 2, 0, 0.9  # by default: crossfade, no colour animation, 0.9 s
RISE = 14  # pixels a page rises while it comes in
STAGGER = 0.08  # share of the transition time between the parts of a page coming in one after another
OUT_SHARE = 0.8  # the old page fades out within this share of the transition time
ZOOM_FROM = 97  # per cent: the picture above grows to its size while its page stays (so it stays in the window)
WASH_PEAK, GLOW_PEAK, GLOW_REST = 16, 60, 35  # per cent: the wash at its strongest; the glow at a turn, and at rest
BREATHE_MS, BREATHE_LOW = 2600, 45  # the breathing edge: ms from bright to dim, and how dim (per cent)
ART_BRIGHTNESS, ART_SATURATION = 0.22, 0.6  # the artwork's colour on the window: dark, not loud
# A new page is added hidden and shown SETTLE_MS later; its animations (and the old page's fade-out) wait HOLD_MS. Kodi
# can draw a control added from Python before it has worked out its animation, at full strength, for one frame (F74);
# hidden it isn't drawn, and shown while its animation still waits (at its start: nothing to see), Kodi leaves it out.
SETTLE_MS, HOLD_MS = 100, 250


def page(kind: str, kicker: str, title: str, body: str = "", meta: str = "", image: str = "") -> dict:
    return {"kind": kind, "kicker": kicker, "title": title, "body": body, "meta": meta, "image": image}


def ago(ts: object, now: float) -> str:
    seconds = max(0, int(now - float(ts or now)))
    if seconds < 60:
        return "just now"
    if seconds < 3600:
        return f"{seconds // 60} min ago"
    return f"{seconds // 3600} h {seconds % 3600 // 60} min ago"


def shorten(text: str, limit: int) -> str:
    """At most limit characters, ending at a sentence or a word."""
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    if len(text) <= limit:
        return text
    cut = text[:limit]
    end = max(cut.rfind(". "), cut.rfind("; "))
    return cut[:end + 1] if end > limit // 2 else cut[:cut.rfind(" ")].rstrip(",;:") + " …"


def fit_lines(text: str, lines: int, chars: int = BODY_CHARS) -> str:
    """The text cut to about as many lines of the card (a text box doesn't clip: more would run over)."""
    kept, used = [], 0
    for line in str(text or "").splitlines():
        need = max(1, -(-len(line) // chars))
        if used + need > lines:
            if lines - used > 0:
                kept.append(shorten(line, (lines - used) * chars))
            break
        kept.append(line)
        used += need
    return "\n".join(kept)


# --- What plays, and what the checks know of it ---------------------------------------------------------------------

RATINGS: dict = {}  # path -> the song's rating, kept while the service runs (one not rated yet is looked up again)


def playing_file() -> str:
    try:
        return xbmc.Player().getPlayingFile()
    except Exception:
        return ""


def same_file(plugin, first: object, second: object) -> bool:
    return bool(first and second) and plugin.canonical_audio_path(str(first)) == plugin.canonical_audio_path(str(second))


def song_rating(plugin, path: str) -> dict:
    if path and path not in RATINGS:
        rating: dict = {}
        try:
            units = plugin.mix_assist_library.resolve([path], plugin.execute_jsonrpc, {})
            store = plugin.mix_assist_cache.RatingCache(plugin.mix_assist_cache_path())
            try:
                rating = (store.get(units[0]["key"]) if units else None) or {}
            finally:
                store.close()
        except Exception as exc:
            log_screen(f"Playback screen: no rating for {path!r} ({exc}).", xbmc.LOGWARNING)
        if len(RATINGS) > 500:
            RATINGS.clear()
        if rating:
            RATINGS[path] = rating
        return rating
    return RATINGS.get(path) or {}


def check_settings(plugin, openness: object, perspective: object) -> str:
    """"Character Close · Intent Cultural" from the settings' indexes; "" for what isn't known."""
    parts = []
    try:
        if isinstance(openness, int):
            parts.append(f"Character {plugin.mix_openness_label(openness)}")
        if isinstance(perspective, int):
            parts.append(f"Intent {plugin.perspective_label(perspective)}")
    except Exception:
        pass
    return " · ".join(parts)


def profile_numbers(profile: dict) -> dict:
    """{dimension: value} from a station's profile (plain values) or a mix's ([average, low, high])."""
    values = profile.get("values") if isinstance(profile.get("values"), dict) else profile
    numbers = {}
    for key, value in (values or {}).items():
        value = value[0] if isinstance(value, (list, tuple)) and value else value
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            numbers[key] = float(value)
    return numbers


def in_words(plugin, key: str, value: float) -> str:
    dimensions = plugin.mix_assist_dimensions
    if key == dimensions.ERA_KEY:
        return f"sounds like {int(round(value))}"
    dimension = next(item for item in dimensions.DIMENSIONS if item.key == key)
    return f"{dimension.name.lower()} {dimension.labels[max(0, min(4, int(round(value / 2.5))))]}"


def song_page() -> dict:
    label = xbmc.getInfoLabel
    album = " · ".join(part for part in (label("MusicPlayer.Album"), label("MusicPlayer.Year")) if part)
    return page("song", "Now playing", label("MusicPlayer.Title") or "?", label("MusicPlayer.Artist"), album,
                label("MusicPlayer.Cover"))


def up_next_page() -> dict:
    songs = []
    for offset in (1, 2, 3):
        title = xbmc.getInfoLabel(f"MusicPlayer.offset({offset}).Title")
        if title:
            artist = xbmc.getInfoLabel(f"MusicPlayer.offset({offset}).Artist")
            songs.append(f"{title} · {artist}" if artist else title)
    if not songs:
        return {}
    return page("up_next", "Up next", songs[0], "\n".join(f"then {song}" for song in songs[1:]))


def judgement_page(plugin, path: str, profile: dict, where: str, meta: str) -> dict:
    """Why this song: the AI's description of it, what it shares with the station's or mix's profile and where it
    lies apart."""
    rating = song_rating(plugin, path)
    reference = profile_numbers(profile)
    values = profile_numbers(rating)
    keys = [key for key in plugin.mix_assist_dimensions.SCALE_KEYS if key in values and key in reference]

    def apart(key: str) -> float:
        return abs(values[key] - reference[key])

    close = [key for key in sorted(keys, key=apart) if apart(key) <= 1.5][:3]
    far = [key for key in sorted(keys, key=apart, reverse=True) if apart(key) >= 3][:2]
    era = plugin.mix_assist_dimensions.ERA_KEY
    if era in values and era in reference:
        (close if abs(values[era] - reference[era]) <= 5 else far).append(era)
    lines = []
    if close:
        lines.append(f"Like {where}: " + ", ".join(in_words(plugin, key, values[key]) for key in close) + ".")
    for key in far:
        lines.append(f"Apart: {in_words(plugin, key, values[key])}, where {where} is "
                     f"{in_words(plugin, key, reference[key]).split(' ', 1)[-1]}.")
    title = str(rating.get("description") or "")
    if not title and not meta:
        return {}
    return page("judgement", "Why this song", shorten(title, 2 * TITLE_CHARS) or "Not rated yet", "\n".join(lines),
                meta)


def sound_page(plugin, kicker: str, profile: dict, meta: str, more: str = "") -> dict:
    """The station's or mix's sound: its profile in words (Character's measure of it)."""
    values = profile_numbers(profile)
    if not values:
        return {}
    words = [in_words(plugin, key, values[key]) for key in plugin.mix_assist_dimensions.ALL_KEYS if key in values]
    title = str(profile.get("description") or "") or ", ".join(words[:3])
    body = " · ".join(words) + (f"\n{more}" if more else "")
    return page("sound", kicker, shorten(title, 2 * TITLE_CHARS), body, meta)


def station_image(plugin, state: dict) -> str:
    favourite = (plugin.find_radio_favourite(favourite_id=str(state["favourite_id"])) if state.get("favourite_id")
                 else None)
    for candidate in ((favourite or {}).get("cover_plain"), (favourite or {}).get("cover"),
                      plugin.station_collage_paths(state)[0]):
        if candidate and os.path.isfile(str(candidate)):
            return str(candidate)
    return ""


def added_songs(event: dict) -> list[str]:
    return [str(item.get("track") if isinstance(item, dict) else item) for item in event.get("added") or [] if item]


def station_pages(plugin, state: dict, now: float) -> tuple[list[dict], list[dict]]:
    """(On air pages, context pages) of a playing station."""
    events = [event for event in state.get("events") or [] if isinstance(event, dict)]
    started = next((event for event in events if event.get("kind") == "started"), {})
    profiles = plugin.radio_profiles(events)
    profile, measured = (profiles[-1][1], profiles[-1][0]) if profiles else ({}, 0)
    song = playing_file()
    entry = next((entry for entry in state.get("queue") or [] if same_file(plugin, entry.get("file"), song)), {})
    verdict = ("The picked song" if same_file(plugin, song, state.get("seed")) else
               "Passed the station's checks" if entry.get("checked") else "Added without a check")
    checks = check_settings(plugin, started.get("openness"), started.get("perspective"))
    name = plugin.station_name(state) or "Radio station"
    intent = str(state.get("intent") or state.get("saved_intent") or "")
    upper = [page("source", "On air", name, intent, plugin.radio_facts(state), station_image(plugin, state)),
             judgement_page(plugin, song, profile, "the station", " · ".join(filter(None, [verdict, checks]))),
             sound_page(plugin, "The station's sound", profile, f"measured {ago(measured, now)}" if measured else "")]

    lower = []
    seed = started.get("seed") or plugin.path_to_label(str(state.get("seed") or ""))
    journey = [f"It started from {seed}, {ago(started.get('ts') or state.get('playing_started_ts'), now)}."]
    if len(profiles) > 1:
        first, last = profile_numbers(profiles[0][1]), profile_numbers(profiles[-1][1])
        moved = [key for key in plugin.mix_assist_dimensions.ALL_KEYS if key in first and key in last
                 and abs(first[key] - last[key]) >= (5 if key == plugin.mix_assist_dimensions.ERA_KEY else 1.5)]
        journey.append("Since then: " + ", ".join(
            f"{in_words(plugin, key, first[key])} → {in_words(plugin, key, last[key]).split(' ', 1)[-1]}"
            for key in moved) + "." if moved else "Since then it has kept close to that song.")
    lower.append(page("journey", "The station's journey", name, "\n".join(journey)))
    for event in reversed(events):  # the last time songs came in: what was added (not what was left out)
        added = added_songs(event)
        if event.get("kind") in ("start_check", "refill") and added:
            source = f" from {event['seed']}" if event.get("seed") else ""
            songs = f"{len(added)} song{'' if len(added) == 1 else 's'}"
            headline = (f"{songs} added{source}" if event.get("kind") == "refill" else f"The first songs: {songs} added")
            lower.append(page("refills", "The station at work", headline, "\n".join(added),
                              ago(event.get("ts"), now) + (" · checked" if event.get("checked") or
                                                           event.get("kind") == "start_check" else "")))
            break
    return upper, lower


def mix_pages(plugin, cache_path: str) -> tuple[list[dict], list[dict]]:
    """(On air pages, context pages) of a playing mix."""
    info = plugin.mix_info_parts(cache_path)
    tracks = plugin.load_mix_by_cache_path(cache_path)
    meta = plugin.get_saved_mix_metadata(cache_path, tracks)
    about = " ".join(str(line) for line in info.get("about") or [] if not str(line).startswith(("(", "Checks:")))
    checks = ("Checks off" if plugin.mix_checks_off(meta) else
              check_settings(plugin, plugin.mix_openness_index(meta), plugin.mix_perspective_index(meta)))
    profile = info.get("profile") or {}
    upper = [page("source", "Mix", info.get("title") or "Mix", about or info.get("from") or "",
                  plugin.plain(info.get("facts") or ""), plugin.existing_mix_collage(cache_path, tracks)),
             judgement_page(plugin, playing_file(), profile, "the mix", checks),
             sound_page(plugin, "The mix's sound", profile, plugin.plain(info.get("rated") or ""),
                        " · ".join(info.get("sound") or []))]
    lower = []
    history = [line for line in str(info.get("history") or "").splitlines()
               if line.strip() and "removed" not in line.lower()]  # nothing about what won't be heard
    if history:
        lower.append(page("history", "The mix's story", info.get("title") or "Mix",
                          plugin.plain("\n".join(history[-3:])), plugin.plain(" · ".join(info.get("made") or []))))
    return upper, lower


def lines_needed(text: str, chars: int = BODY_CHARS) -> int:
    return sum(max(1, -(-len(line) // chars)) for line in str(text or "").splitlines())


def chunks(text: str, lines: int, chars: int = BODY_CHARS) -> list[str]:
    """A long text in as few parts of at most lines (of chars) as it takes, each filled up and ending at a sentence
    (a sentence too long for a part goes on in the next at a word: nothing is cut off); paragraphs stay lines."""
    text = str(text or "").replace("[CR]", "\n").replace("\r", "")
    parts: list[str] = []
    current = ""
    for paragraph in (part.strip() for part in re.split(r"\n\s*\n|\n", text)):
        if not paragraph:
            continue
        starts = True  # the paragraph's first sentence goes on a line of its own
        for sentence in re.split(r"(?<=[.!?])\s+", paragraph):
            for word in [sentence] if lines_needed(sentence, chars) <= lines else sentence.split(" "):
                joined = f"{current}{chr(10) if starts else ' '}{word}" if current else word
                if current and lines_needed(joined, chars) > lines:
                    parts.append(current)
                    joined = word
                current, starts = joined, False
    if current:
        parts.append(current)
    return parts


def lower_visible_lines(title: str) -> int:
    """How many body lines the window below shows at once under a title of one line or two."""
    return LOWER_BODY_LINES + (1 if len(shorten(title, 2 * SMALL_CHARS)) <= SMALL_CHARS else 0)


def scroll_lines(seconds: int, visible: int) -> int:
    """The most lines a page below can hold: those shown at once, and as many more as scroll by within its time at
    the fastest pace that can still be read."""
    return visible + max(0, int((seconds - SCROLL_DELAY - SCROLL_END) / SCROLL_LINE_FAST))


def scroll_timing(body: str, visible: int, seconds: int) -> tuple[int, int, int] | None:
    """How a text longer than the window scrolls, for Kodi's text box (autoScroll): (ms before it moves, ms a line
    takes, ms its end stays before it starts again), so that all of it has gone by within the page's time; None for a
    text that fits."""
    lines = lines_needed(body, WRAP_CHARS)
    if lines <= visible:
        return None
    line = (seconds - SCROLL_DELAY - SCROLL_END) / (lines - visible)
    return SCROLL_DELAY * 1000, int(1000 * min(SCROLL_LINE_SLOW, max(SCROLL_LINE_FAST, line))), SCROLL_END * 1000


def text_pages(kind: str, kicker: str, title: str, text: str, source: str, seconds: int = LOWER_SECONDS) -> list[dict]:
    """A text for the window below: one page that scrolls; only a text too long to scroll by within a page's time
    (seconds) in parts, each a page, as even in length as the sentences allow (not a full part and a short rest). The
    meta line tells where it comes from."""
    most = scroll_lines(seconds, lower_visible_lines(title))
    parts = chunks(text, most, WRAP_CHARS)
    if len(parts) > 1:
        even = -(-sum(lines_needed(part, WRAP_CHARS) for part in parts) // len(parts))
        parts = next(fewer for fewer in (chunks(text, limit, WRAP_CHARS) for limit in range(even, most + 1))
                     if len(fewer) <= len(parts))
    return [dict(page(kind, kicker, title, part, source + (f" · {number} of {len(parts)}" if len(parts) > 1 else "")),
                 part=number) for number, part in enumerate(parts, start=1)]


def album_facts() -> dict:
    """What Kodi tells of the playing song's album: its name, artist, year, genre and label, and the song."""
    label = xbmc.getInfoLabel
    return {"album": label("MusicPlayer.Album"),
            "artist": label("MusicPlayer.AlbumArtist") or label("MusicPlayer.Artist"),
            "year": label("MusicPlayer.Year"), "genre": label("MusicPlayer.Genre"),
            "label": label("MusicPlayer.Property(Album_Label)"), "song": label("MusicPlayer.Title")}


def page_about(item: dict) -> str:
    """What a page is about, as the Discogs names tell it: "the artist 'Gong'"."""
    return f"the {item['kind']} {item['title']!r}"


def library_pages(album_note=None, seconds: int = LOWER_SECONDS, names=None) -> list[dict]:
    """The artist's and the album's description from Kodi's library (what the scrapers brought), each a page that
    scrolls (a very long one in parts, text_pages). An album without one gets album_note(album_facts()) if that has
    one: {"text", "source"}. Discogs's markup is made readable: names(text, what it is about) with the names behind
    Discogs's numbers (DiscogsNames.readable), or without them (discogs.readable)."""
    label = xbmc.getInfoLabel
    readable = names or (lambda text, about: discogs.readable(text))
    facts = album_facts()
    album, year = facts["album"], facts["year"]
    album_title = f"{album} ({year})" if album and year else album
    pages = []
    artist = label("MusicPlayer.Artist")
    biography = readable(label("MusicPlayer.Property(Artist_Description)"), f"the artist {artist!r}")
    if artist and biography.strip():
        pages += text_pages("artist", "The artist", artist, biography, "From Kodi's library", seconds)
    if album_title:
        description = readable(label("MusicPlayer.Property(Album_Description)"), f"the album {album_title!r}")
        note = None if description.strip() or not album_note else album_note(facts)
        if description.strip():
            pages += text_pages("album", "The album", album_title, description, "From Kodi's library", seconds)
        elif note:
            pages += text_pages("album", "The album", album_title, note["text"], note["source"], seconds)
    return pages


def page_key(item: dict) -> str:
    """Tells pages apart: their kind, and which part of a long text."""
    return f"{item['kind']}:{item.get('part', 0)}"


def playing_source(plugin) -> tuple[str, object]:
    """("station", its state), ("mix", its cache path), or ("", None) when neither plays."""
    if plugin.radio_phase() == "playing":
        return "station", plugin.get_radio_state()
    cache_path = plugin.playing_mix_cache_path()
    return ("mix", cache_path) if cache_path else ("", None)


def build_pages(plugin, now: float, context: "ContextNotes | None" = None,
                albums: "AlbumNotes | None" = None,
                lower_seconds: int = LOWER_SECONDS,
                names: "discogs.DiscogsNames | None" = None) -> tuple[list[dict], list[dict]]:
    """(On air pages, context pages), each in its order; ([], []) when neither a station nor a mix plays. A page
    below stays lower_seconds: how much of a long text it can scroll by. names: the Discogs names, looked up when
    the listener allows it ("playback_screen_discogs")."""
    kind, source = playing_source(plugin)
    if not kind:
        return [], []
    upper, lower = station_pages(plugin, source, now) if kind == "station" else mix_pages(plugin, source)
    upper = [song_page()] + upper + [up_next_page()]
    look_up = plugin.get_setting_bool("playback_screen_discogs", True)
    lower = library_pages((lambda facts: albums.note(plugin, facts)) if albums else None, lower_seconds,
                          (lambda text, about: names.readable(text, about, look_up)) if names else None) + lower
    if context:
        lower = context.pages(plugin, kind, source) + lower
    upper = sorted((item for item in upper if item), key=lambda item: UPPER_ORDER.index(item["kind"]))
    lower = sorted((item for item in lower if item), key=lambda item: LOWER_ORDER.index(item["kind"]))
    return upper, lower


# --- The context Claude writes: background, era and scene, once per station or mix, when the screen is first shown
# for it (the listener's choice of the cheaper way), kept in the profile folder. ------------------------------------

CONTEXT_FILE = "playback_context.json"
CONTEXT_KEEP = 200  # stations and mixes kept
CONTEXT_RETRY_SECONDS = 600  # after a failed request
CONTEXT_PROMPT = """You write short notes for a screen a listener sees while a radio station or a mix from their own
music library plays. Write as a well-read music journalist and DJ would: about the music as its makers meant it and
where it comes from, not about its popularity or charts.

You get the station's or mix's first song (the seed), what it is about (its intent, if stated) and artists it plays.
Write three notes about the music it plays:
- "background": its cultural background: where it comes from, the movement or tradition, and what it stood for.
- "era": its epoch: when this music was made, what the time was like for it, and when its sound comes from.
- "scene": its scene: the places, clubs, labels or radio it lived on, and artists who shaped it (name some of those
  playing where they belong to it).
Each note has a headline of at most 6 words and a text of 2 or 3 sentences, at most 55 words. Only state what you
are sure of; leave out dates, places and names you are not sure of. Plain text, no lists, no markdown."""
CONTEXT_SCHEMA = {
    "type": "object",
    "properties": {"notes": {"type": "array", "items": {
        "type": "object",
        "properties": {"kind": {"type": "string", "enum": ["background", "era", "scene"]},
                       "headline": {"type": "string"}, "text": {"type": "string"}},
        "required": ["kind", "headline", "text"]}}},
    "required": ["notes"],
}
CONTEXT_KICKERS = {"background": "Background", "era": "The era", "scene": "The scene"}


def context_key(kind: str, source) -> str:
    """A favourite station keeps its notes; any other station has them while it plays; a mix keeps its own."""
    if kind == "station":
        return f"favourite:{source['favourite_id']}" if source.get("favourite_id") else \
            f"station:{int(source.get('playing_started_ts') or 0)}"
    return f"mix:{os.path.basename(str(source))}"


def context_message(plugin, kind: str, source) -> str:
    if kind == "station":
        seed, intent = str(source.get("seed") or ""), str(source.get("intent") or source.get("saved_intent") or "")
        files = [entry.get("file") for entry in source.get("queue") or [] if entry.get("file")]
        name = plugin.station_name(source)
    else:
        info = plugin.mix_info_parts(source)
        files = plugin.load_mix_by_cache_path(source)
        seed = files[0] if files else ""
        intent = " ".join(str(line) for line in info.get("about") or [] if not str(line).startswith(("(", "Checks:")))
        name = info.get("title") or ""
    artists = []
    for label in (plugin.path_to_label(str(path)) for path in files):
        artist = label.split(" - ", 1)[0].strip()
        if artist and artist not in artists:
            artists.append(artist)
    return "\n".join(filter(None, [
        f"A {'radio station' if kind == 'station' else 'mix'}" + (f" called {name!r}" if name else "") + ".",
        f"Seed: {plugin.path_to_label(seed)}" if seed else "",
        f"What it is about: {intent}" if intent else "",
        f"Artists it plays: {', '.join(artists[:15])}" if artists else ""]))


class ContextNotes:
    """Claude's notes per station or mix: read from the file, asked for in a thread of their own when missing."""

    def __init__(self):
        self.thread: threading.Thread | None = None
        self.failed: dict = {}  # key -> when a request failed

    def path(self, plugin) -> str:
        return os.path.join(plugin.get_profile_dir(), CONTEXT_FILE)

    def load(self, plugin) -> dict:
        try:
            with open(self.path(plugin), encoding="utf-8") as handle:
                return json.load(handle)
        except (OSError, ValueError):
            return {}

    def pages(self, plugin, kind: str, source) -> list[dict]:
        key = context_key(kind, source)
        notes = (self.load(plugin).get(key) or {}).get("notes") or []
        if not notes:
            self.request(plugin, kind, source, key)
        return [page(note["kind"], CONTEXT_KICKERS.get(note["kind"], "Context"), str(note.get("headline") or ""),
                     str(note.get("text") or ""), "Written by Claude")
                for note in notes if note.get("kind") in CONTEXT_KICKERS]

    def request(self, plugin, kind: str, source, key: str) -> None:
        if self.thread and self.thread.is_alive():
            return
        if time.time() - self.failed.get(key, 0) < CONTEXT_RETRY_SECONDS:
            return
        try:
            ask = plugin.mix_assist_ask()
            message = context_message(plugin, kind, source)
        except Exception as exc:  # no Claude CLI: no notes
            self.failed[key] = time.time()
            log_ai(f"Playback screen: no context notes for {key} ({exc}).")
            return
        log_ai(f"Playback screen: asking for the context notes of {key}:\n{message}")
        self.thread = threading.Thread(target=self.ask, args=(plugin, ask, key, message), daemon=True)
        self.thread.start()

    def ask(self, plugin, ask, key: str, message: str) -> None:
        started = time.time()
        try:
            answer = ask(CONTEXT_PROMPT, CONTEXT_SCHEMA, message, effort="low")
            notes = [note for note in answer.get("notes") or [] if isinstance(note, dict)]
            stored = self.load(plugin)
            stored[key] = {"ts": int(time.time()), "notes": notes}
            for old in sorted(stored, key=lambda item: stored[item].get("ts", 0))[:-CONTEXT_KEEP]:
                del stored[old]
            self.save(plugin, stored)
            log_ai(f"Playback screen: {len(notes)} context note(s) for {key} in {time.time() - started:.0f} s: "
                   + "; ".join(f"{note.get('kind')}: {note.get('headline')!r}" for note in notes))
        except Exception as exc:
            self.failed[key] = time.time()
            log_ai(f"Playback screen: the context notes for {key} failed ({exc}).", xbmc.LOGWARNING)

    def save(self, plugin, stored: dict) -> None:
        target = self.path(plugin)
        with open(target + ".part", "w", encoding="utf-8") as handle:
            json.dump(stored, handle, ensure_ascii=False, indent=1)
        os.replace(target + ".part", target)


# --- The album: Kodi's library has no description of many albums. Claude looks such an album up on the web and writes
# a note about it, once per album, when the screen first shows a song of it (only when it is looked at, as the
# context notes); the note is kept in the profile folder, and so is "nothing found" (not asked again). -------------

ALBUM_FILE = "playback_albums.json"
ALBUM_KEEP = 3000  # albums kept
ALBUM_RETRY_SECONDS = 1800  # after a failed request
ALBUM_TIMEOUT = 300  # a search on the web took 11 to 20 s in the first tries (2026-12-09)
ALBUM_PROMPT = """You write a short note about one album for a screen a listener sees while a song of it plays from
their own music library. Write as a well-read music journalist and DJ would: about the album as its makers meant it,
not about charts or sales.

Look the album up on the web first (an encyclopedia, a discography database, the label's or the artist's pages,
reviews), and write only what you found there or are sure of. Tell, as far as known: when and where it was recorded
and released, who made it (line-up, producer, label), what it sounds like, and where it stands in the artist's work
and its time. If you find nothing reliable about this very album (a compilation the listener made, a bootleg, another
album of the same name), set "found" to false and leave the text empty.

The text has 3 to 5 sentences, at most 90 words. Plain text, no lists, no markdown. "sources": the names of the
sites the note relies on (e.g. "Wikipedia", "Discogs")."""
ALBUM_SCHEMA = {
    "type": "object",
    "properties": {"found": {"type": "boolean"}, "text": {"type": "string"},
                   "sources": {"type": "array", "items": {"type": "string"}}},
    "required": ["found", "text", "sources"],
}


def album_key(facts: dict) -> str:
    """An album by its artist and name, the case left aside; "" without a name."""
    album = re.sub(r"\s+", " ", str(facts.get("album") or "")).strip()
    artist = re.sub(r"\s+", " ", str(facts.get("artist") or "")).strip()
    return f"{artist.casefold()}|{album.casefold()}" if album else ""


def album_message(facts: dict) -> str:
    return "\n".join(filter(None, [
        f"Album: {facts.get('album')}",
        f"Album artist: {facts['artist']}" if facts.get("artist") else "",
        f"Year (in the listener's library): {facts['year']}" if facts.get("year") else "",
        f"Genre (in the listener's library): {facts['genre']}" if facts.get("genre") else "",
        f"Label: {facts['label']}" if facts.get("label") else "",
        f"The song of it that plays: {facts['song']}" if facts.get("song") else ""]))


def album_source(sources: object) -> str:
    """The meta line of a note from the web: "From the web by Claude: Wikipedia, Discogs" (the first three)."""
    names = [str(name).strip() for name in sources or [] if str(name).strip()] if isinstance(sources, list) else []
    return "From the web by Claude" + (f": {', '.join(names[:3])}" if names else "")


class AlbumNotes:
    """Claude's notes about albums from the web: read from the file (once, then kept in memory), asked for in a
    thread of their own when missing and the listener allows the look-up ("playback_screen_album_web")."""

    def __init__(self):
        self.thread: threading.Thread | None = None
        self.failed: dict = {}  # key -> when a request failed
        self.stored: dict | None = None
        self.arrived = ""  # the key of the last note that came in, until the screen has taken notice
        self.lock = threading.Lock()

    def path(self, plugin) -> str:
        return os.path.join(plugin.get_profile_dir(), ALBUM_FILE)

    def load(self, plugin) -> dict:
        if self.stored is None:
            try:
                with open(self.path(plugin), encoding="utf-8") as handle:
                    self.stored = json.load(handle)
            except (OSError, ValueError):
                self.stored = {}
        return self.stored

    def note(self, plugin, facts: dict) -> dict | None:
        """{"text", "source"} for the album, or None: none found, not looked up (yet), or not allowed."""
        key = album_key(facts)
        if not key:
            return None
        known = self.load(plugin).get(key)
        if known is None:
            if plugin.get_setting_bool("playback_screen_album_web", True):
                self.request(plugin, key, facts)
            return None
        if not known.get("found") or not str(known.get("text") or "").strip():
            return None
        return {"text": str(known["text"]), "source": album_source(known.get("sources"))}

    def request(self, plugin, key: str, facts: dict) -> None:
        if self.thread and self.thread.is_alive():
            return
        if time.time() - self.failed.get(key, 0) < ALBUM_RETRY_SECONDS:
            return
        message = album_message(facts)
        try:
            ask = plugin.mix_assist_ask()
        except Exception as exc:  # no Claude CLI: only what Kodi's library knows
            self.failed[key] = time.time()
            log_ai(f"Playback screen: the album {key!r} is not looked up on the web ({exc}).")
            return
        log_ai(f"Playback screen: Kodi's library has no description of the album {key!r}; Claude looks it up on the "
               f"web ({', '.join(plugin.mix_assist_claude.WEB_TOOLS)}):\n{message}")
        self.thread = threading.Thread(target=self.ask, args=(plugin, ask, key, message), daemon=True)
        self.thread.start()

    def ask(self, plugin, ask, key: str, message: str) -> None:
        started = time.time()
        try:
            answer = ask(ALBUM_PROMPT, ALBUM_SCHEMA, message, effort="low", tools=plugin.mix_assist_claude.WEB_TOOLS,
                         timeout=ALBUM_TIMEOUT)
            found = bool(answer.get("found")) and bool(str(answer.get("text") or "").strip())
            entry = {"ts": int(time.time()), "found": found,
                     "text": str(answer.get("text") or "").strip() if found else "",
                     "sources": [str(name) for name in answer.get("sources") or []] if found else []}
            with self.lock:
                stored = self.load(plugin)
                stored[key] = entry
                for old in sorted(stored, key=lambda item: stored[item].get("ts", 0))[:-ALBUM_KEEP]:
                    del stored[old]
                self.save(plugin, stored)
            self.arrived = key if found else ""
            if found:
                log_ai(f"Playback screen: a note about the album {key!r} from the web in "
                       f"{time.time() - started:.0f} s ({album_source(entry['sources'])}): {entry['text']}")
            else:
                log_ai(f"Playback screen: nothing reliable about the album {key!r} on the web "
                       f"({time.time() - started:.0f} s); it is not looked up again.")
        except Exception as exc:
            self.failed[key] = time.time()
            log_ai(f"Playback screen: looking up the album {key!r} on the web failed ({exc}); tried again in "
                   f"{ALBUM_RETRY_SECONDS // 60} min at the earliest.", xbmc.LOGWARNING)

    def save(self, plugin, stored: dict) -> None:
        target = self.path(plugin)
        with open(target + ".part", "w", encoding="utf-8") as handle:
            json.dump(stored, handle, ensure_ascii=False, indent=1)
        os.replace(target + ".part", target)


# --- The windows ---------------------------------------------------------------------------------------------------

def dots(right: int, y: int, index: int, count: int, room: int = COLUMN_WIDTH) -> list[dict]:
    """A dot per page, right-aligned within room (the width right of the kicker), the shown one in the highlight
    colour: pictures (incipit-dot.png, tinted), so no font needs the characters. Too many for the room even when
    closer together: a counter instead ("3 / 20")."""
    if count < 2:
        return []
    step = next((step for step in (DOT_STEP, DOT_STEP_TIGHT) if (count - 1) * step + DOT <= room), 0)
    if not step:
        return [{"type": "label", "x": right - room, "y": y - (LINE["kicker"] - DOT) // 2, "w": room,
                 "h": LINE["kicker"], "font": FONTS["kicker"], "color": TEXT_META, "align": "right", "role": "dots",
                 "text": f"{index + 1} / {count}"}]
    left = right - (count - 1) * step - DOT
    return [{"type": "image", "x": left + number * step, "y": y, "w": DOT, "h": DOT, "file": DOT_IMAGE,
             "color": "accent" if number == index else TEXT_META, "dot": True, "role": "dots"}
            for number in range(count)]


def upper_height() -> int:
    return (HERO_HEIGHT + PAD + LINE["kicker"] + 2 * LINE["title"] + UPPER_BODY_LINES * LINE["body"] + 10
            + LINE["meta"] + PAD)


def lower_height() -> int:
    return PAD + LINE["kicker"] + 2 * LINE["small"] + LOWER_BODY_LINES * LINE["body"] + 10 + LINE["meta"] + PAD


def card_colour(opacity: int) -> str:
    """The windows' colour for Kodi (AARRGGBB) at opacity per cent: 0 leaves only the text and pictures."""
    return f"{round(255 * min(100, max(0, opacity)) / 100):02X}{CARD_RGB}"


def faded(colour: str, opacity: int) -> str:
    """An AARRGGBB colour with its alpha at opacity per cent of its own (the body text's E0 at 50 %: 70)."""
    return f"{round(int(colour[:2], 16) * min(100, max(0, opacity)) / 100):02X}{colour[2:]}"


def window_layout(width: int, which: str, item: dict, index: int, count: int, image: str = "",
                  seconds: int = LOWER_SECONDS, opacity: int = OPACITY) -> list[dict]:
    """The controls of one window showing one page: "upper" (a picture on top, a large headline) or "lower" (text
    only, smaller). Each is {"type": image|label|text, "x", "y", "w", "h", ...}; pure, so it can be tested. The
    windows have a fixed height, so the one below stays where it is whatever the page above holds. A text longer
    than the window below scrolls within the page's time (seconds): its spec has "scroll" (scroll_timing). The card
    is as opaque as opacity (per cent) says."""
    x, w = width - MARGIN - COLUMN_WIDTH, COLUMN_WIDTH
    inner = w - 2 * PAD
    upper = which == "upper"
    y = TOP if upper else TOP + upper_height() + GAP
    height = upper_height() if upper else lower_height()
    specs = [{"type": "image", "x": x, "y": y, "w": w, "h": height, "file": WHITE,
              "color": card_colour(opacity), "role": "card"},
             {"type": "image", "x": x, "y": y, "w": 6, "h": height, "file": WHITE, "color": "accent", "role": "bar"}]
    cy = y
    if upper:
        if image:
            specs.append({"type": "image", "x": x + 6, "y": y, "w": w - 6, "h": HERO_HEIGHT, "file": image,
                          "aspect": 1, "hero": True, "role": "hero"})
        cy += HERO_HEIGHT
    cy += PAD
    specs.append({"type": "label", "x": x + PAD, "y": cy, "w": inner, "h": LINE["kicker"], "font": FONTS["kicker"],
                  "color": "accent", "text": f"[B]{item['kicker'].upper()}[/B]", "role": "kicker"})
    room = inner - len(item["kicker"]) * KICKER_CHAR - 2 * GAP
    specs += dots(x + w - PAD, cy + (LINE["kicker"] - DOT) // 2, index, count, room)
    cy += LINE["kicker"]
    font, line, chars = ("title", LINE["title"], TITLE_CHARS) if upper else ("small", LINE["small"], SMALL_CHARS)
    title = shorten(item["title"], 2 * chars)
    title_lines = 2 if len(title) > chars else 1
    specs.append({"type": "text", "x": x + PAD, "y": cy, "w": inner, "h": title_lines * line, "font": FONTS[font],
                  "color": TEXT, "text": title, "role": "title"})
    cy += title_lines * line + 6
    visible = UPPER_BODY_LINES if upper else LOWER_BODY_LINES + 2 - title_lines
    scroll = None if upper else scroll_timing(item.get("body") or "", visible, seconds)
    if scroll:  # the whole text in a box as high as the window shows; Kodi's text box scrolls it
        specs.append({"type": "text", "x": x + PAD, "y": cy, "w": inner, "h": visible * LINE["body"],
                      "font": FONTS["body"], "color": TEXT_BODY, "text": str(item["body"]).strip(),
                      "scroll": scroll, "role": "body"})
    elif body := fit_lines(item.get("body") or "", visible):
        lines = sum(max(1, -(-len(part) // BODY_CHARS)) for part in body.splitlines())
        specs.append({"type": "text", "x": x + PAD, "y": cy, "w": inner, "h": lines * LINE["body"],
                      "font": FONTS["body"], "color": TEXT_BODY, "text": body, "role": "body"})
    if item.get("meta"):
        specs.append({"type": "label", "x": x + PAD, "y": y + height - PAD - LINE["meta"], "w": inner,
                      "h": LINE["meta"], "font": FONTS["meta"], "color": TEXT_META, "text": item["meta"],
                      "role": "meta"})
    return specs


FLASHES = ("wash", "glow", "sheen")  # the colour animation's layers that light up and go with each page
Look = namedtuple("Look", "page colour transition")  # how a page turns: PAGE_TURNS, COLOUR_TURNS, seconds
STEPS = {"hero": 0, "kicker": 1, "dots": 1, "title": 2, "body": 3, "meta": 3}  # the staggered reveal's order


def played(attributes: str) -> tuple[str, str]:
    """An animation Kodi plays once, from its start, on the first frame the control is drawn: a "conditional" one whose
    condition is always true. Kodi plays "visible" and "hidden" only when a skin condition changes, never for
    Control.setVisible (F73), and jumps a conditional one to its end only when a window opens, not for a control added
    to an open window. Set anew on a control (setAnimations), it plays again from its start."""
    return "conditional", f"{attributes} condition=true"


def fade_in(ms: int, delay: int = 0) -> tuple[str, str]:
    return played(f"effect=fade start=0 end=100 time={ms}" + (f" delay={delay}" if delay else ""))


def rise_in(ms: int, delay: int = 0) -> tuple[str, str]:
    return played(f"effect=slide start=0,{RISE} end=0,0 time={ms} tween=cubic easing=out"
                  + (f" delay={delay}" if delay else ""))


def flash(peak: int, ms: int) -> list[tuple[str, str]]:
    """Up to peak per cent in the first third of ms, then gone (Kodi multiplies the two fades)."""
    rise = round(ms * 0.3)
    return [played(f"effect=fade start=0 end={peak} time={rise}"),
            played(f"effect=fade start=100 end=0 delay={rise} time={ms - rise}")]


def held(animations: list[tuple[str, str]], ms: int) -> list[tuple[str, str]]:
    """The animations, each starting ms later (added to its delay): the page waits at its start while it is shown."""
    if not ms:
        return list(animations)
    out = []
    for event, attributes in animations:
        match = re.search(r"(?:^| )delay=(\d+)", attributes)
        if match:
            attributes = attributes.replace(f"delay={match.group(1)}", f"delay={int(match.group(1)) + ms}", 1)
        else:
            attributes = attributes.replace(" condition=", f" delay={ms} condition=", 1) if " condition=" in attributes \
                else f"{attributes} delay={ms}"
        out.append((event, attributes))
    return out


def page_out(look: Look) -> tuple[str, str] | None:
    """How the old page goes while the new one comes in: fading out (a crossfade), or None: at once."""
    if look.page in ("none", "fade"):
        return None
    return played(f"effect=fade start=100 end=0 time={round(OUT_SHARE * look.transition * 1000)}")


def turn_specs(specs: list[dict], look: Look, art: str = "", stay_ms: int = 0) -> tuple[list[dict], list[dict]]:
    """The window's controls (window_layout) as (backing, content), each spec with its animations ("anim": (event,
    attributes) for Kodi). The backing is the window itself: the card, the glow at rest, the edge (unless it sweeps in
    with each page); it stays while pages turn. The content is the page: the layers of the colour animation under it
    (art: the artwork's colour as AARRGGBB, for "artwork"), then the page, each part coming in as look says; the sheen
    over it. stay_ms: how long the page stays (the slow zoom takes that long). Pure, so it can be tested."""
    ms = round(look.transition * 1000)
    card = next(spec for spec in specs if spec["role"] == "card")
    bar = next(spec for spec in specs if spec["role"] == "bar")
    whole = {key: card[key] for key in ("x", "y", "w", "h")}
    breathing = ([("conditional", f"effect=fade start=100 end={BREATHE_LOW} time={BREATHE_MS} condition=true "
                                  "pulse=true")] if look.colour == "breathe" else [])
    backing = [dict(card, anim=[])]
    if look.colour == "glow":
        backing.append(dict(whole, type="image", file=GLOW_IMAGE, color=f"accent@{GLOW_REST}", role="glow", anim=[]))
    layers = []
    if look.colour == "artwork" and art:
        layers.append(dict(whole, type="image", file=WHITE, color=art, role="tint", anim=[fade_in(ms)]))
    elif look.colour == "wash":
        layers.append(dict(whole, type="image", file=WHITE, color="accent", role="wash",
                           anim=flash(WASH_PEAK, round(1.4 * ms))))
    elif look.colour == "glow":
        layers.append(dict(whole, type="image", file=GLOW_IMAGE, color="accent", role="glow",
                           anim=flash(GLOW_PEAK, round(1.6 * ms))))
    if look.page == "sweep":  # the edge draws itself anew from the top with each page
        layers.append(dict(bar, anim=breathing + [
            played(f"effect=zoom start=100,0 end=100,100 center={bar['x']},{bar['y']} time={ms} tween=cubic "
                   "easing=out")]))
    else:
        backing.append(dict(bar, anim=breathing))
    content = []
    for spec in specs:
        if spec["role"] in ("card", "bar"):
            continue
        delay = round(STAGGER * ms * STEPS.get(spec["role"], 3)) if look.page == "stagger" else 0
        anim = {"none": [], "fade": [fade_in(ms)], "crossfade": [fade_in(ms)], "zoom": [fade_in(ms)]}.get(
            look.page, [fade_in(ms, delay), rise_in(ms, delay)])
        if look.page == "zoom" and spec["role"] == "hero" and stay_ms:
            anim = anim + [played(f"effect=zoom start={ZOOM_FROM} end=100 center=auto time={stay_ms}")]
        content.append(dict(spec, anim=anim))
    if look.colour == "sheen":
        content.append(dict(whole, type="image", file=SHEEN_IMAGE, color="FFFFFFFF", role="sheen",
                            anim=flash(100, round(1.4 * ms))))
    return backing, layers + content


ARTWORK_COLOURS: dict = {}  # picture -> its colour on the window ("RRGGBB", "" for none), kept while the service runs


def readable_picture(path: str) -> str:
    """A file the picture can be read from: the path itself, the file inside Kodi's image:// address, or the copy in
    Kodi's thumbnail cache (embedded covers); "" when none is there."""
    if not path:
        return ""
    candidates = [path]
    if path.startswith("image://"):
        candidates.append(unquote(path[len("image://"):].rstrip("/")))
    cache_name = getattr(xbmc, "getCacheThumbName", None)
    if cache_name:
        try:
            name = os.path.splitext(cache_name(path))[0]
            candidates += [xbmcvfs.translatePath(f"special://thumbnails/{name[0]}/{name}{ext}")
                           for ext in (".jpg", ".png")]
        except Exception:
            pass
    return next((candidate for candidate in candidates if candidate and os.path.isfile(candidate)), "")


def artwork_colour(path: str) -> str:
    """The picture's main colour, made dark and quiet for the window ("RRGGBB"), the colourful pixels counting most;
    "" for a picture without colour (black and white) or one that can't be read (or without Pillow)."""
    if path in ARTWORK_COLOURS:
        return ARTWORK_COLOURS[path]
    colour, why = "", ""
    readable = readable_picture(path)
    try:
        from PIL import Image
        with Image.open(readable) as picture:
            small = picture.convert("RGB").resize((24, 24))  # getpixel: in old and new Pillow alike
            pixels = [small.getpixel((x, y)) for y in range(24) for x in range(24)]
        weights = [(colorsys.rgb_to_hsv(*(value / 255 for value in pixel)), pixel) for pixel in pixels]
        total = sum(saturation * value for (_hue, saturation, value), _pixel in weights)
        if total / len(pixels) < 0.06:
            why = "hardly any colour in it"
        else:
            red, green, blue = (sum(pixel[channel] * saturation * value for (_h, saturation, value), pixel in weights)
                                / total / 255 for channel in range(3))
            hue, saturation, _value = colorsys.rgb_to_hsv(red, green, blue)
            colour = "".join(f"{round(255 * part):02X}" for part in
                             colorsys.hsv_to_rgb(hue, min(ART_SATURATION, saturation), ART_BRIGHTNESS))
    except Exception as exc:
        why = f"not readable ({exc})" if readable else "no file of it found"
    ARTWORK_COLOURS[path] = colour
    log_screen(f"Playback screen: the artwork's colour of {path}: " + (f"#{colour}." if colour else f"none, {why}."))
    return colour


class PageWindow:
    """One window: its pages, the one shown, its controls."""

    def __init__(self, which: str):
        self.which = which
        self.pages: list[dict] = []
        self.kind, self.index, self.shown_ts = "", 0, 0.0
        self.extra = 0.0  # seconds this page stays beyond the pace set (LOWER_JITTER, below only)
        self.backing: list = []  # the window itself (the card, ...): stays while pages turn
        self.backing_key = ""  # what the backing was made of: drawn anew when that changes
        self.content: list = []  # the page on it
        self.roles: list = []  # what each of the content's controls is (window_layout's "role")
        self.leaving: list = []  # the page before, while it fades out
        self.leaving_until = 0.0  # when that is removed

    @property
    def controls(self) -> list:
        """The window and its page (not the page that is leaving)."""
        return self.backing + self.content


class PlaybackScreen:
    """Follows the window and the playback once a second (the service's tick) and keeps the two windows on the
    full-screen music screen while a station or a mix plays."""

    def __init__(self, plugin_loader):
        self.plugin_loader = plugin_loader
        self.upper, self.lower = PageWindow("upper"), PageWindow("lower")
        self.context = ContextNotes()
        self.albums = AlbumNotes()
        self.names = discogs.DiscogsNames(lambda: self.plugin_loader().get_profile_dir(),
                                          lambda: self.plugin_loader().get_setting("playback_screen_discogs_token", ""))
        self.names_pending = False  # the names in the description below came in from Discogs: shown again with them
        self.album_pending = False  # a note about the playing album came in: the window below turns to it
        self.turned_off = False  # the listener turned the screen off ("playback_screen")
        self.pace_seconds: tuple = ()  # how long a page stays above and below, as last logged
        self.opacity: int | None = None  # how opaque the windows are (per cent), as last logged
        self.content_opacity: int | None = None  # how opaque their text and artwork are (per cent), as last logged
        self.turn: Look | None = None  # how a page turns, as last logged
        self.song, self.window, self.accent = "", None, "FF4A90D9"
        self.lower_restart = False
        self.lower_about: tuple = ()  # the artist or album whose description is below

    @property
    def controls(self) -> list:
        return self.upper.controls + self.upper.leaving + self.lower.controls + self.lower.leaving

    def tick(self, now: float | None = None) -> None:
        now = time.time() if now is None else now
        for window in (self.upper, self.lower):  # the page before has faded out
            if window.leaving and now >= window.leaving_until:
                self.drop(window.leaving)
                window.leaving = []
        plugin = self.plugin_loader()
        if not plugin.get_setting_bool("playback_screen", True):
            if not self.turned_off:
                self.turned_off = True
                log_screen("Playback screen: off (Settings > Screen > Show the playback screen).")
            if self.controls:
                self.hide("turned off in the settings")
            return
        if self.turned_off:
            self.turned_off = False
            log_screen("Playback screen: on again (Settings > Screen > Show the playback screen).")
        upper_seconds, lower_seconds = self.pace(plugin)
        self.look(plugin)
        try:
            here = xbmcgui.getCurrentWindowId() == VISUALISATION_WINDOW and xbmc.Player().isPlayingAudio()
            song = xbmc.Player().getPlayingFile() if here else ""
        except Exception:
            here, song = False, ""
        if not here:
            if self.controls:
                self.hide("the full-screen music screen was left or the music stopped")
            return
        first, new_song = not self.controls, song != self.song
        if new_song and not first:
            self.lower_restart = True  # the window below turns to the new song's artist, once the one above has
        if self.albums.arrived:
            arrived, self.albums.arrived = self.albums.arrived, ""
            self.album_pending = not first and arrived == album_key(album_facts())
        if self.names.arrived:
            arrived, self.names.arrived = self.names.arrived, ""
            shown = self.lower.pages[self.lower.index] if self.lower.pages and self.lower.controls else None
            self.names_pending = bool(shown) and not first and page_about(shown) == arrived
        upper_due = first or new_song or (now - self.upper.shown_ts >= upper_seconds
                                          and now - self.lower.shown_ts >= QUIET_SECONDS)
        lower_due = (first or self.lower_restart or self.album_pending or self.names_pending
                     or now - self.lower.shown_ts >= lower_seconds + self.lower.extra
                     or (not self.lower.controls and now - self.lower.shown_ts >= QUIET_SECONDS))
        if not upper_due and not lower_due:
            return
        upper, lower = build_pages(plugin, now, self.context, self.albums, lower_seconds, self.names)
        if not upper:
            if self.controls:
                self.hide("neither a station nor a mix plays")
            return
        if first:
            try:
                self.accent = plugin.skin_highlight()[0]
            except Exception:
                pass
        self.song = song
        if upper_due:
            self.show(self.upper, upper, 0 if first or new_song else self.next_index(self.upper, upper), now,
                      "a new song" if new_song and not first else "")
        # the window below waits while the one above has just changed (never both at once), except at the start
        if lower_due and (first or now - self.upper.shown_ts >= QUIET_SECONDS or not lower):
            # a new artist starts again with its description; the same artist's goes on where it was
            restart = (self.lower_restart and lower and lower[0]["kind"] in ("artist", "album")
                       and (lower[0]["kind"], lower[0]["title"]) != self.lower_about)
            self.lower_restart = False
            album_at = next((at for at, item in enumerate(lower) if item["kind"] == "album"), -1)
            arrived, self.album_pending = self.album_pending and album_at >= 0, False
            named = self.names_pending and self.lower.kind in [page_key(item) for item in lower]
            self.names_pending = False
            why = "a new artist" if restart else ""
            if first or restart:
                index = 0
            elif arrived:  # the note about the album that plays came in from the web: shown at once
                index, why = album_at, "the album's note came in from the web"
            elif named:  # the same page again, with the names Discogs gave for its numbers
                index = [page_key(item) for item in lower].index(self.lower.kind)
                why = "its names came in from Discogs"
            elif now - self.lower.shown_ts < lower_seconds + self.lower.extra and self.lower.controls:
                return  # a new song, but nothing of it to show below: the page stays its time
            else:
                index = self.next_index(self.lower, lower)
            self.show(self.lower, lower, index, now, why)
            if lower and lower[index]["kind"] in ("artist", "album"):
                self.lower_about = (lower[index]["kind"], lower[index]["title"])

    def pace(self, plugin) -> tuple[int, int]:
        """How long a page stays above and below (Settings > Screen), logged when it changes."""
        upper = max(5, plugin.get_setting_int("playback_screen_upper_seconds", 15))
        lower = max(15, plugin.get_setting_int("playback_screen_lower_seconds", 60))
        if (upper, lower) != self.pace_seconds:
            log_screen(f"Playback screen: a page stays {upper} s above and {lower} s below (Settings > Screen)"
                       + (f"; before {self.pace_seconds[0]} s and {self.pace_seconds[1]} s." if self.pace_seconds
                          else "."))
            self.pace_seconds = (upper, lower)
        return upper, lower

    def look(self, plugin) -> tuple[int, int]:
        """How opaque the windows, and their text and artwork, are (Settings > Screen), logged when it changes; the
        next page drawn has it (the settings are changed away from the full-screen music screen, so on the way back
        the windows are drawn anew)."""
        opacity = min(100, max(0, plugin.get_setting_int("playback_screen_opacity", 90)))
        if opacity != self.opacity:
            log_screen(f"Playback screen: the windows are {opacity} % opaque (colour {card_colour(opacity)}, "
                       f"Settings > Screen)" + (f"; before {self.opacity} %." if self.opacity is not None else "."))
            self.opacity = opacity
        text = min(100, max(20, plugin.get_setting_int("playback_screen_content_opacity", 100)))
        if text != self.content_opacity:
            log_screen(f"Playback screen: the text and the artwork are {text} % opaque (headline "
                       f"{faded(TEXT, text)}, body {faded(TEXT_BODY, text)}, small print {faded(TEXT_META, text)}; "
                       f"the kicker, the dots and the artwork above {faded('FFFFFFFF', text)}; Settings > Screen)"
                       + (f"; before {self.content_opacity} %." if self.content_opacity is not None else "."))
            self.content_opacity = text
        page = plugin.get_setting_int("playback_screen_page_turn", 2)
        colour = plugin.get_setting_int("playback_screen_colour_turn", 0)
        try:
            transition = float(plugin.get_setting("playback_screen_transition", "0.9"))
        except (TypeError, ValueError):
            transition = TRANSITION
        turn = Look(PAGE_TURNS[page] if 0 <= page < len(PAGE_TURNS) else PAGE_TURNS[PAGE_TURN],
                    COLOUR_TURNS[colour] if 0 <= colour < len(COLOUR_TURNS) else COLOUR_TURNS[COLOUR_TURN],
                    round(min(2.0, max(0.5, transition)), 1))
        if turn != self.turn:
            log_screen(f"Playback screen: a page turns with {TURN_NAMES[turn.page]}, its colour with "
                       f"{TURN_NAMES[turn.colour]}, in {turn.transition:.1f} s" + (
                           f" (the old page fades out in {OUT_SHARE * turn.transition:.1f} s)"
                           if page_out(turn) else "") + " (Settings > Screen)"
                       + (f"; before {TURN_NAMES[self.turn.page]}, {TURN_NAMES[self.turn.colour]}, "
                          f"{self.turn.transition:.1f} s." if self.turn else "."))
            self.turn = turn
        return opacity, text

    @staticmethod
    def next_index(window: PageWindow, pages: list[dict]) -> int:
        keys = [page_key(item) for item in pages]
        return (keys.index(window.kind) + 1) % len(pages) if window.kind in keys else 0

    def show(self, window: PageWindow, pages: list[dict], index: int, now: float, why: str = "") -> None:
        """The page on the window: the window itself stays (drawn anew only when what it is made of changed), the
        page before goes as the page turn says (fading out, or at once), the new one comes in."""
        shown_before = window.shown_ts
        window.pages, window.shown_ts = pages, now
        window.extra = random.uniform(0, LOWER_JITTER) if window.which == "lower" else 0.0
        if not pages:
            self.remove(window)
            window.kind, window.index = "", 0
            return
        window.kind, window.index = page_key(pages[index]), index
        # One Window object for as long as the controls are there: Kodi removes controls only through the object
        # that added them (removed through another one, they stayed on the screen in the prototype's first test).
        kodi_window = self.window = self.window or xbmcgui.Window(VISUALISATION_WINDOW)
        width = kodi_window.getWidth() or 1920
        cover = xbmc.getInfoLabel("MusicPlayer.Cover")
        image = pages[index].get("image") or (cover if window.which == "upper" else "")
        seconds = self.pace_seconds[1] if self.pace_seconds else LOWER_SECONDS
        opacity = OPACITY if self.opacity is None else self.opacity
        look = self.turn or Look(PAGE_TURNS[PAGE_TURN], COLOUR_TURNS[COLOUR_TURN], TRANSITION)
        art = ""
        if look.colour == "artwork":  # the picture above, or the song's cover below
            shade = artwork_colour(image or cover)
            art = f"{card_colour(opacity)[:2]}{shade}" if shade else ""
        stay = (self.pace_seconds[0] if window.which == "upper" else seconds) if self.pace_seconds else 0
        backing, content = turn_specs(window_layout(width, window.which, pages[index], index, len(pages), image,
                                                    seconds, opacity), look, art, 1000 * stay)
        key = json.dumps([backing, self.accent], sort_keys=True)
        out = page_out(look)
        fresh = key != window.backing_key or not window.backing
        if fresh:  # the window anew: nothing to turn from
            self.remove(window)
            window.backing, window.backing_key = self.build(kodi_window, backing)[0], key
        elif window.content:  # the page before goes
            self.drop(window.leaving)
            # The flashes (wash, glow, sheen) are over and gone: with a fade-out in place of their animations they
            # would light up once more.
            keep = [control for control, role in zip(window.content, window.roles)
                    if (out and role not in FLASHES) or role == "tint"]
            self.drop([control for control in window.content if control not in keep])
            roles = dict(zip(window.content, window.roles))
            # A picture still growing (slow zoom, the page turned early: a new song) keeps its size while it fades:
            # its animations replaced, it would jump to its full size.
            grown = (ZOOM_FROM + (100 - ZOOM_FROM) * min(1.0, (now - shown_before) / stay)
                     if look.page == "zoom" and stay else 100)
            hold_size = [played(f"effect=zoom start={grown:.1f} end={grown:.1f} center=auto time=1")] \
                if grown < 99.95 else []
            for control in keep:  # under the new page: it comes in over them; the fade-out plays from its start
                control.setAnimations((hold_size if roles[control] == "hero" else [])
                                      + (held([out], HOLD_MS) if out else []))
            window.leaving = keep
            window.leaving_until = now + look.transition + 0.1
        window.content, texts = self.build(kodi_window, content, hidden=True)  # shown below (F74)
        window.roles = [spec["role"] for spec in content]
        scrolled = ""
        for control, text, scroll in texts:
            control.setText(text)
            if scroll:  # Kodi moves it: ms before it moves, ms a line takes, ms its end stays
                control.autoScroll(*scroll)
                scrolled = (f"; its text scrolls ({lines_needed(text, WRAP_CHARS)} lines, about "
                            f"{len(text)} characters: still {scroll[0] // 1000} s, a line every "
                            f"{scroll[1] / 1000:.1f} s, its end stays {scroll[2] // 1000} s)")
        animated = False
        for control, spec in zip((window.backing if fresh else []) + window.content,
                                 (backing if fresh else []) + content):
            if spec["anim"]:  # played from the first frame Kodi works it out (played()), after HOLD_MS
                control.setAnimations(held(spec["anim"], HOLD_MS))
                animated = True
        if animated:  # a few frames hidden: Kodi starts the animations, so the page is shown at their start (F74)
            xbmc.sleep(SETTLE_MS)
        for control in window.content:
            control.setVisible(True)
        log_screen(f"Playback screen, {window.which} window: page {index + 1} of {len(pages)} "
                   f"({', '.join(item['kind'] for item in pages)}), {pages[index]['kind']} "
                   f"{pages[index]['title']!r}" + (f" ({pages[index]['meta']})" if pages[index].get("meta") else "")
                   + (f", {why}" if why else "") + scrolled
                   + (f"; stays {self.pace_seconds[1] + window.extra:.1f} s ({self.pace_seconds[1]} s and "
                      f"{window.extra:.1f} s at random)" if window.which == "lower" and self.pace_seconds else "")
                   + f"; comes in with {TURN_NAMES[look.page]}"
                   + (f" and {TURN_NAMES[look.colour]}" if look.colour != "none" else "") + f" ({look.transition:.1f} s"
                   + (f", the window's colour #{art[2:]}" if art else "")
                   + (f"; added hidden, shown {SETTLE_MS / 1000:.1f} s later; the animations start "
                      f"{HOLD_MS / 1000:.2f} s later" if animated else "") + ")"
                   + (f", over the page before ({len(window.leaving)} controls leaving)" if window.leaving else "")
                   + f"; {len(window.controls)} controls.")

    def build(self, kodi_window, specs: list[dict], hidden: bool = False) -> tuple[list, list]:
        """Kodi's controls for the specs, added to the window: (the controls, [(text box, its text, its scroll)]).
        hidden: hidden from the moment Kodi makes them (setVisible before they are added); shown with setVisible."""
        controls, texts = [], []
        content_opacity = CONTENT_OPACITY if self.content_opacity is None else self.content_opacity
        for spec in specs:
            color = spec.get("color")
            if color == "accent":
                color = self.accent
            elif str(color).startswith("accent@"):
                color = faded(self.accent, int(color.split("@")[1]))
            if spec["type"] != "image" or spec.get("dot") or spec.get("hero"):  # the text, the dots, the artwork
                color = faded(color or "FFFFFFFF", content_opacity)
            if spec["type"] == "image":  # Kodi takes no colorDiffuse=None: a picture is passed without one
                tint = {"colorDiffuse": color} if color else {}
                control = xbmcgui.ControlImage(spec["x"], spec["y"], spec["w"], spec["h"], spec["file"],
                                               aspectRatio=spec.get("aspect", 0), **tint)
            elif spec["type"] == "label":
                control = xbmcgui.ControlLabel(spec["x"], spec["y"], spec["w"], spec["h"], spec["text"],
                                               font=spec["font"], textColor=color,
                                               alignment=XBFONT_RIGHT if spec.get("align") == "right" else 0)
            else:
                control = xbmcgui.ControlTextBox(spec["x"], spec["y"], spec["w"], spec["h"], font=spec["font"],
                                                 textColor=color)
                texts.append((control, spec["text"], spec.get("scroll")))
            if hidden:
                control.setVisible(False)
            controls.append(control)
        if controls:
            kodi_window.addControls(controls)
        return controls, texts

    def drop(self, controls: list) -> None:
        if not controls:
            return
        try:
            self.window.removeControls(controls)
        except Exception as exc:  # Kodi unloads the window when it is left: its controls are gone with it
            log_screen(f"Playback screen: the controls were gone already ({exc}).", xbmc.LOGWARNING)

    def remove(self, window: PageWindow | None = None) -> None:
        for each in [window] if window else [self.upper, self.lower]:
            self.drop(each.leaving + each.content + each.backing)
            each.leaving, each.content, each.backing, each.roles, each.backing_key = [], [], [], [], ""

    def hide(self, why: str) -> None:
        self.remove()
        self.window = None  # a new one next time: Kodi may have made the window anew meanwhile
        self.upper, self.lower, self.song = PageWindow("upper"), PageWindow("lower"), ""
        self.lower_restart, self.lower_about, self.album_pending = False, (), False
        log_screen(f"Playback screen hidden: {why}.")
