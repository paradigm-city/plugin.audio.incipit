"""The playback screen (roadmap I36, prototype): while a station or a mix plays, a feed of stories over Kodi's
full-screen music screen, where the listener's visualisation runs and the skin shows the song.

A Python add-on can't be a visualisation (those are compiled add-ons), so the service lays its own controls onto
that window (Window(12006).addControls): unlike a dialog they take no keys, so the OSD, skip and pause work as
always. The feed reads like a blog's: one story at a time in a large card (a picture, a kicker, a headline, a few
lines, when), the stories shown before it below as small cards. A new song starts with "Now playing" and brings every
card up to date; after that the stories rotate every ROTATE_SECONDS. The prototype's stories: what plays, why this
song (what the checks know of it: Character's ratings against the station's or mix's profile, whether Intent judged
it), the station or mix, its sound, what the checks turned down and why, what happened last, what comes next; the
context and the AI's suggestions come later (I36).
"""

from __future__ import annotations

import os
import re
import time

import xbmc
import xbmcaddon
import xbmcgui

from logs import log_general

VISUALISATION_WINDOW = 12006  # Kodi's full-screen music screen (WINDOW_VISUALISATION)
ROTATE_SECONDS = 20  # how long a story stays in front (short while testing; a setting later)
EARLIER = 2  # stories shown before, as small cards below the front one
ORDER = ("now_playing", "judgement", "source", "sound", "turned_down", "latest", "up_next")  # the rotation

# The look, in the skin's coordinates (1920 x 1080 for most skins; the column is laid out from the window's width).
COLUMN_WIDTH, MARGIN, TOP, GAP, PAD = 600, 60, 130, 18, 28  # TOP: below the clock most skins show
HERO_HEIGHT = 220
FONTS = {"kicker": "font10", "title": "font45", "body": "font12", "meta": "font10", "small": "font14"}
LINE = {"kicker": 34, "title": 58, "body": 36, "meta": 32, "small": 44}  # line heights of those fonts
TITLE_CHARS, BODY_CHARS, BODY_LINES = 32, 60, 5  # about as many characters as fit on a line of the card (Arctic Fuse)
CARD, CARD_EARLIER = "E6101318", "B3101318"
TEXT, TEXT_BODY, TEXT_META = "FFFFFFFF", "E0FFFFFF", "99FFFFFF"
FADE_IN = [("visible", "effect=fade start=0 end=100 time=450"),
           ("visible", "effect=slide start=0,-36 end=0,0 time=450 tween=cubic easing=out")]

WHITE = os.path.join(xbmcaddon.Addon().getAddonInfo("path"), "resources", "skins", "Default", "media",
                     "musicip-white.png")


def story(kind: str, kicker: str, title: str, body: str = "", meta: str = "", image: str = "") -> dict:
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


def now_playing_story() -> dict:
    label = xbmc.getInfoLabel
    album = " · ".join(part for part in (label("MusicPlayer.Album"), label("MusicPlayer.Year")) if part)
    return story("now_playing", "Now playing", label("MusicPlayer.Title") or "?", label("MusicPlayer.Artist"),
                 album, label("MusicPlayer.Cover"))


def up_next_story() -> dict:
    songs = []
    for offset in (1, 2, 3):
        title = xbmc.getInfoLabel(f"MusicPlayer.offset({offset}).Title")
        if title:
            artist = xbmc.getInfoLabel(f"MusicPlayer.offset({offset}).Artist")
            songs.append(f"{title} · {artist}" if artist else title)
    if not songs:
        return {}
    return story("up_next", "Up next", songs[0], "\n".join(f"then {song}" for song in songs[1:]))


def station_stories(plugin, state: dict, now: float) -> list[dict]:
    name = plugin.station_name(state) or "Radio station"
    intent = str(state.get("intent") or state.get("saved_intent") or "")
    favourite = (plugin.find_radio_favourite(favourite_id=str(state["favourite_id"])) if state.get("favourite_id")
                 else None)
    image = ""
    for candidate in ((favourite or {}).get("cover_plain"), (favourite or {}).get("cover"),
                      plugin.station_collage_paths(state)[0]):
        if candidate and os.path.isfile(str(candidate)):
            image = str(candidate)
            break
    stories = [story("source", "On air", name, shorten(intent, 260), plugin.radio_facts(state), image)]
    events = [event for event in state.get("events") or [] if isinstance(event, dict)]
    started = next((event for event in events if event.get("kind") == "started"), {})
    checks = check_settings(plugin, started.get("openness"), started.get("perspective"))
    profiles = plugin.radio_profiles(events)
    profile, measured = (profiles[-1][1], profiles[-1][0]) if profiles else ({}, 0)
    song = playing_file()
    entry = next((entry for entry in state.get("queue") or []
                  if same_file(plugin, entry.get("file"), song)), {})
    verdict = ("The picked song" if same_file(plugin, song, state.get("seed")) else
               "Passed the station's checks" if entry.get("checked") else "Added without a check")
    stories.append(judgement_story(plugin, song, profile, "the station", " · ".join(filter(None, [verdict, checks]))))
    stories.append(sound_story(plugin, "The station's sound", profile, f"measured {ago(measured, now)}"
                               if measured else ""))
    for event in reversed(events):  # the last check that turned songs down, and why
        turned = [item for item in (event.get("removed") or []) + (event.get("skipped") or [])
                  if isinstance(item, dict) and item.get("track")]
        if turned:
            item = turned[int(now // ROTATE_SECONDS) % len(turned)]
            stories.append(story("turned_down", "Turned down", plugin.plain(item["track"]),
                                 plugin.plain(item.get("reason") or ""),
                                 f"{len(turned)} turned down at the last check, {ago(event.get('ts'), now)}"))
            break
    for event in reversed(events):
        lines = plugin.format_radio_event(event)
        if lines and event.get("kind") != "started":
            headline = shorten(plugin.plain(lines[0]), 2 * TITLE_CHARS)
            details = plugin.plain("\n".join(line.lstrip("- ") for line in lines[1:4]))
            stories.append(story("latest", "Latest on the station", headline, details, ago(event.get("ts"), now)))
            break
    return [item for item in stories if item]


def mix_stories(plugin, cache_path: str) -> list[dict]:
    info = plugin.mix_info_parts(cache_path)
    tracks = plugin.load_mix_by_cache_path(cache_path)
    meta = plugin.get_saved_mix_metadata(cache_path, tracks)
    about = " ".join(str(line) for line in info.get("about") or [] if not str(line).startswith(("(", "Checks:")))
    stories = [story("source", "Mix", info.get("title") or "Mix", shorten(about or info.get("from") or "", 260),
                     plugin.plain(info.get("facts") or ""), plugin.existing_mix_collage(cache_path, tracks))]
    checks = ("Checks off" if plugin.mix_checks_off(meta) else
              check_settings(plugin, plugin.mix_openness_index(meta), plugin.mix_perspective_index(meta)))
    profile = info.get("profile") or {}
    stories.append(judgement_story(plugin, playing_file(), profile, "the mix", checks))
    stories.append(sound_story(plugin, "The mix's sound", profile, plugin.plain(info.get("rated") or ""),
                               " · ".join(info.get("sound") or [])))
    changes = [line for line in info.get("changes") or [] if not line.startswith("(")]
    if changes:
        headline = shorten(plugin.plain(changes[0]), 2 * TITLE_CHARS)
        stories.append(story("turned_down", "Taken out by the checks", headline, plugin.plain("\n".join(changes[1:3])),
                             f"{len(changes)} change(s) at the last check"))
    history = [line for line in str(info.get("history") or "").splitlines() if line.strip()]
    if history:
        stories.append(story("latest", "Latest on the mix", shorten(plugin.plain(history[-1]), 2 * TITLE_CHARS)))
    return [item for item in stories if item]


# --- What the checks know of the song: Character's ratings (the AI's description of its album or track and its
# values on the 8 dimensions) against the station's or mix's profile, and Intent's verdict. ---------------------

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
            log_general(f"Playback screen: no rating for {path!r} ({exc}).", xbmc.LOGWARNING)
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


def judgement_story(plugin, path: str, profile: dict, where: str, meta: str) -> dict:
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
    return story("judgement", "Why this song", shorten(title, 2 * TITLE_CHARS) or "Not rated yet", "\n".join(lines),
                 meta)


def sound_story(plugin, kicker: str, profile: dict, meta: str, more: str = "") -> dict:
    """The station's or mix's sound: its profile in words (Character's measure of it)."""
    values = profile_numbers(profile)
    if not values:
        return {}
    words = [in_words(plugin, key, values[key]) for key in plugin.mix_assist_dimensions.ALL_KEYS if key in values]
    title = str(profile.get("description") or "") or ", ".join(words[:3])
    body = " · ".join(words) + (f"\n{more}" if more else "")
    return story("sound", kicker, shorten(title, 2 * TITLE_CHARS), body, meta)


def playing_source(plugin) -> tuple[str, object]:
    """("station", its state), ("mix", its cache path), or ("", None) when neither plays."""
    if plugin.radio_phase() == "playing":
        return "station", plugin.get_radio_state()
    cache_path = plugin.playing_mix_cache_path()
    return ("mix", cache_path) if cache_path else ("", None)


def build_stories(plugin, now: float) -> list[dict]:
    kind, source = playing_source(plugin)
    if not kind:
        return []
    stories = [now_playing_story()]
    stories += station_stories(plugin, source, now) if kind == "station" else mix_stories(plugin, source)
    up_next = up_next_story()
    stories += [up_next] if up_next else []
    return sorted(stories, key=lambda item: ORDER.index(item["kind"]))


def feed_layout(width: int, front: dict, earlier: list[dict]) -> list[dict]:
    """The controls of the feed, top to bottom: the front story in a large card, the earlier ones small below it.
    Each is {"type": image|label|text, "x", "y", "w", "h", ...}; pure, so it can be tested."""
    x, w = width - MARGIN - COLUMN_WIDTH, COLUMN_WIDTH
    inner = w - 2 * PAD
    specs: list[dict] = []
    y = TOP
    hero = HERO_HEIGHT if front.get("image") else 0
    title_lines = 2 if len(front.get("title") or "") > TITLE_CHARS else 1
    body = front.get("body") or ""
    body_lines = min(BODY_LINES, sum(-(-len(line) // BODY_CHARS) or 1 for line in body.splitlines()))
    height = (hero + PAD + LINE["kicker"] + title_lines * LINE["title"]
              + (body_lines * LINE["body"] + 10 if body_lines else 0) + (LINE["meta"] if front.get("meta") else 0) + PAD)
    specs.append({"type": "image", "x": x, "y": y, "w": w, "h": height, "file": WHITE, "color": CARD, "front": True})
    specs.append({"type": "image", "x": x, "y": y, "w": 6, "h": height, "file": WHITE, "color": "accent", "front": True})
    if hero:
        specs.append({"type": "image", "x": x + 6, "y": y, "w": w - 6, "h": hero, "file": front["image"],
                      "aspect": 1, "front": True})
    cy = y + hero + PAD
    specs.append({"type": "label", "x": x + PAD, "y": cy, "w": inner, "h": LINE["kicker"], "font": FONTS["kicker"],
                  "color": "accent", "text": f"[B]{front['kicker'].upper()}[/B]", "front": True})
    cy += LINE["kicker"]
    specs.append({"type": "text", "x": x + PAD, "y": cy, "w": inner, "h": title_lines * LINE["title"],
                  "font": FONTS["title"], "color": TEXT, "text": front["title"], "front": True})
    cy += title_lines * LINE["title"]
    if body_lines:
        specs.append({"type": "text", "x": x + PAD, "y": cy + 6, "w": inner, "h": body_lines * LINE["body"],
                      "font": FONTS["body"], "color": TEXT_BODY, "text": front["body"], "front": True})
        cy += body_lines * LINE["body"] + 10
    if front.get("meta"):
        specs.append({"type": "label", "x": x + PAD, "y": cy, "w": inner, "h": LINE["meta"], "font": FONTS["meta"],
                      "color": TEXT_META, "text": front["meta"], "front": True})
    y += height + GAP
    for item in earlier:
        small = PAD // 2 + LINE["kicker"] + LINE["small"] + PAD // 2
        specs.append({"type": "image", "x": x, "y": y, "w": w, "h": small, "file": WHITE, "color": CARD_EARLIER})
        specs.append({"type": "label", "x": x + PAD, "y": y + PAD // 2, "w": inner, "h": LINE["kicker"],
                      "font": FONTS["kicker"], "color": TEXT_META, "text": f"[B]{item['kicker'].upper()}[/B]"})
        specs.append({"type": "label", "x": x + PAD, "y": y + PAD // 2 + LINE["kicker"], "w": inner,
                      "h": LINE["small"], "font": FONTS["small"], "color": TEXT_BODY, "text": item["title"]})
        y += small + GAP
    return specs


class PlaybackScreen:
    """Follows the window and the playback once a second (the service's tick) and keeps the feed on the
    full-screen music screen while a station or a mix plays."""

    def __init__(self, plugin_loader):
        self.plugin_loader = plugin_loader
        self.controls: list = []
        self.stories: list[dict] = []
        self.front, self.shown_ts, self.song = 0, 0.0, ""
        self.current = ""  # the kind of story in front
        self.window = None
        self.earlier: list[str] = []  # the kinds shown before, newest first; each drawn as it is now
        self.accent = "FF4A90D9"

    def tick(self, now: float | None = None) -> None:
        now = time.time() if now is None else now
        try:
            here = xbmcgui.getCurrentWindowId() == VISUALISATION_WINDOW and xbmc.Player().isPlayingAudio()
            song = xbmc.Player().getPlayingFile() if here else ""
        except Exception:
            here, song = False, ""
        if not here:
            if self.controls:
                self.hide("the full-screen music screen was left or the music stopped")
            return
        if not self.controls or song != self.song:
            plugin = self.plugin_loader()
            self.stories = build_stories(plugin, now)
            if not self.stories:
                if self.controls:
                    self.hide("neither a station nor a mix plays")
                return
            first = not self.controls
            if first:
                try:
                    self.accent = plugin.skin_highlight()[0]
                except Exception:
                    pass
            self.song = song
            self.show(0, now, "shown" if first else "a new song")
        elif now - self.shown_ts >= ROTATE_SECONDS:
            self.stories = build_stories(self.plugin_loader(), now)  # the station may have moved on meanwhile
            if not self.stories:
                self.hide("neither a station nor a mix plays")
                return
            kinds = [item["kind"] for item in self.stories]
            index = kinds.index(self.current) if self.current in kinds else -1
            self.show((index + 1) % len(self.stories), now, "rotated")

    def show(self, index: int, now: float, why: str) -> None:
        new = self.stories[index]["kind"]
        if self.controls and self.current:  # the story in front moves down into the feed
            self.earlier = [self.current] + self.earlier
        present = {item["kind"] for item in self.stories}
        self.earlier = [kind for number, kind in enumerate(self.earlier)
                        if kind != new and kind in present and kind not in self.earlier[:number]][:EARLIER]
        self.remove()
        self.front, self.shown_ts, self.current = index, now, new
        # One Window object for as long as the controls are there: Kodi removes controls only through the object
        # that added them (removed through another one, they stayed on the screen in the prototype's first test).
        window = self.window = self.window or xbmcgui.Window(VISUALISATION_WINDOW)
        width = window.getWidth() or 1920
        by_kind = {item["kind"]: item for item in self.stories}
        earlier = [by_kind[kind] for kind in self.earlier]  # as they are now: a new song changes them too
        specs = feed_layout(width, self.stories[index], earlier)
        controls, texts, animated = [], [], []
        for spec in specs:
            color = self.accent if spec.get("color") == "accent" else spec.get("color")
            if spec["type"] == "image":  # Kodi takes no colorDiffuse=None: a picture is passed without one
                tint = {"colorDiffuse": color} if color else {}
                control = xbmcgui.ControlImage(spec["x"], spec["y"], spec["w"], spec["h"], spec["file"],
                                               aspectRatio=spec.get("aspect", 0), **tint)
            elif spec["type"] == "label":
                control = xbmcgui.ControlLabel(spec["x"], spec["y"], spec["w"], spec["h"], spec["text"],
                                               font=spec["font"], textColor=color)
            else:
                control = xbmcgui.ControlTextBox(spec["x"], spec["y"], spec["w"], spec["h"], font=spec["font"],
                                                 textColor=color)
                texts.append((control, spec["text"]))
            controls.append(control)
            if spec.get("front"):
                animated.append(control)
        window.addControls(controls)
        for control, text in texts:
            control.setText(text)
        for control in animated:
            control.setAnimations(FADE_IN)
            control.setVisible(False)
            control.setVisible(True)
        self.controls = controls
        front = self.stories[index]
        log_general(f"Playback screen {why}: story {index + 1} of {len(self.stories)}, {front['kind']} "
                    f"{front['title']!r}" + (f"; earlier: {', '.join(repr(item['title']) for item in earlier)}"
                                             if earlier else "") + f"; {len(controls)} controls, width {width}.")

    def remove(self) -> None:
        if not self.controls:
            return
        try:
            self.window.removeControls(self.controls)
        except Exception as exc:  # Kodi unloads the window when it is left: its controls are gone with it
            log_general(f"Playback screen: the controls were gone already ({exc}).", xbmc.LOGWARNING)
        self.controls = []

    def hide(self, why: str) -> None:
        self.remove()
        self.window = None  # a new one next time: Kodi may have made the window anew meanwhile
        self.stories, self.earlier, self.song, self.current = [], [], "", ""
        log_general(f"Playback screen hidden: {why}.")
