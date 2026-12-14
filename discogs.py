# -*- coding: utf-8 -*-
"""Readable descriptions: the markup Discogs writes into its texts, decoded.

Kodi's artist scraper brings many descriptions from Discogs as Discogs writes them: names as links ("[a=Depeche
Mode]", "[l=Mute]"), often only as numbers ("[a251429]" an artist, "[l7801]" a label, "[m=573528]" an album,
"[r24780749]" a release), links ("[url=https://...]text[/url]") and formatting ("[b]", "[i]", "[u]"). Some album
descriptions from Wikipedia keep "[citation needed]" and footnote numbers ("[16]").

readable() turns such a text into plain text: a name stays, a number becomes the name Discogs has for it (when it is
known, else it is left out), links and formatting go. The names are looked up on Discogs's public API, only for the
texts the screen is about to show, one after another within Discogs's limit (25 a minute without an account, 60 with
a token), and kept for good in the profile folder ("discogs_names.json"; "" for a number Discogs doesn't know). Only
the number goes to Discogs, with a generic program name, and the listener's personal access token if they gave one
(Settings > Screen): on 2026-12-14 Discogs answered every look-up without one with "401 Unauthorized".
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import xbmc

from logs import log_screen

NAMES_FILE = "discogs_names.json"
API = "https://api.discogs.com"
USER_AGENT = "Incipit/1.0 +https://kodi.tv"  # Discogs asks for a program name; nothing about the listener
PATHS = {"a": "artists", "l": "labels", "m": "masters", "r": "releases"}
TIMEOUT = 10
PAUSE = 2.5  # seconds between look-ups when Discogs says few are left in its minute (25 a minute without an account)
SPARE = 5  # look-ups left in Discogs's minute below which it pauses
BUSY_PAUSE = 60  # after "too many requests"
RETRY_SECONDS = 600  # after Discogs couldn't be reached

# A reference by number: [a251429], [a=251429], [l7801], [m=573528], [r24780749] (any case).
NUMBERED = re.compile(r"\[([alrmALRM])=?(\d+)\]")
NAMED = re.compile(r"\[([alAL])=([^\]\[]+)\]")  # [a=Depeche Mode], [L=Mute]
URL = re.compile(r"\[url=[^\]]*\](.*?)\[/url\]", re.IGNORECASE | re.DOTALL)
URL_BARE = re.compile(r"\[url\](.*?)\[/url\]", re.IGNORECASE | re.DOTALL)
FORMATTING = re.compile(r"\[/?(?:b|i|u|s)\]|\[/?url[^\]]*\]", re.IGNORECASE)
CITATION = re.compile(r"\[(?:citation needed|\d{1,3})\]", re.IGNORECASE)  # Wikipedia's; not years ("[1990]")
DISAMBIGUATION = re.compile(r"\s\(\d+\)$")  # Discogs tells artists of the same name apart: "Gong (2)"


def key(kind: str, number: str) -> str:
    return f"{kind.lower()}{int(number)}"


def references(text: str) -> list[str]:
    """The numbers in the text Discogs is asked about ("a251429", ...), in order, each once."""
    seen = []
    for kind, number in NUMBERED.findall(text or ""):
        if key(kind, number) not in seen:
            seen.append(key(kind, number))
    return seen


def plain_name(name: str) -> str:
    return DISAMBIGUATION.sub("", name.strip())


def readable(text: str, names: dict | None = None) -> str:
    """The text without Discogs's markup: names kept, numbers as their names (names: key -> name; an unknown or
    unfound one is left out), links as their text, formatting and Wikipedia's citation marks gone. Pure."""
    if not text or "[" not in text:
        return text
    names = names or {}
    text = URL.sub(lambda match: match.group(1), text)
    text = URL_BARE.sub(lambda match: match.group(1), text)
    text = NUMBERED.sub(lambda match: names.get(key(*match.groups())) or "", text)  # before [a=Name]: [a=251429]
    text = NAMED.sub(lambda match: plain_name(match.group(2)), text)
    text = FORMATTING.sub("", text)
    text = CITATION.sub("", text)
    # where something was left out: no double spaces, no space before punctuation, no empty brackets
    text = re.sub(r"\(\s*\)", "", text)
    text = re.sub(r"[ \t]{2,}", " ", text)
    text = re.sub(r" +([,.;:!?)])", r"\1", text)
    return re.sub(r"[ \t]+\n", "\n", text).strip()


def name_of(kind: str, answer: dict) -> str:
    """The name Discogs gives: an artist's or label's name (without "(2)"), an album's or release's title."""
    return plain_name(str(answer.get("name" if kind in ("a", "l") else "title") or ""))


class DiscogsNames:
    """The names behind the numbers: read from the file once, looked up in a thread of their own when missing."""

    def __init__(self, folder_of, token_of=lambda: ""):
        self.folder_of = folder_of  # () -> the profile folder
        self.token_of = token_of  # () -> the listener's Discogs personal access token, "" for none
        self.refused_token: str | None = None  # Discogs wanted a (valid) token: this one, until it changes
        self.stored: dict | None = None
        self.thread: threading.Thread | None = None
        self.wanted: list[str] = []
        self.about = ""  # the text the last names asked for are in, for the log and the screen
        self.failed_at = 0.0
        self.arrived = ""  # what the names that came in were for ("the artist 'Gong'"), until the screen took notice
        self.lock = threading.Lock()

    def path(self) -> str:
        return os.path.join(self.folder_of(), NAMES_FILE)

    def load(self) -> dict:
        if self.stored is None:
            try:
                with open(self.path(), encoding="utf-8") as handle:
                    self.stored = json.load(handle)
            except (OSError, ValueError):
                self.stored = {}
        return self.stored

    def readable(self, text: str, about: str, look_up: bool = True) -> str:
        """The text made readable with the names known; the missing ones looked up in the background (look_up)."""
        if not text or "[" not in text:
            return text
        with self.lock:
            known = dict(self.load())
        missing = [ref for ref in references(text) if ref not in known]
        if missing and look_up:
            self.request(missing, about)
        return readable(text, known)

    def request(self, missing: list[str], about: str) -> None:
        if self.thread and self.thread.is_alive():
            with self.lock:
                added = [ref for ref in missing if ref not in self.wanted]
                self.wanted += added
                if added:
                    self.about = about
            return
        if time.time() - self.failed_at < RETRY_SECONDS:
            return
        if self.refused_token is not None and self.token_of().strip() == self.refused_token:
            return  # a token first (or another one): asking again would be refused again
        self.wanted, self.about = list(missing), about
        log_screen(f"Discogs names: {about} has {len(missing)} name(s) only as Discogs numbers "
                   f"({', '.join(missing[:12])}{' ...' if len(missing) > 12 else ''}); looked up on Discogs.")
        self.thread = threading.Thread(target=self.look_up, daemon=True)
        self.thread.start()

    def look_up(self) -> None:
        started, found, unknown = time.time(), 0, 0
        while True:
            with self.lock:
                if not self.wanted:
                    break
                ref = self.wanted.pop(0)
                if ref in self.load():
                    continue
            try:
                name, left = self.ask(ref)
            except HTTPError as exc:
                if exc.code == 404:  # Discogs doesn't know it (removed or merged): not asked again
                    name, left = "", SPARE + 1
                elif exc.code == 401:
                    self.refuse(ref, found)
                    return
                elif exc.code == 429:
                    log_screen(f"Discogs names: Discogs asks to wait (too many look-ups); {BUSY_PAUSE} s.",
                               xbmc.LOGWARNING)
                    with self.lock:
                        self.wanted.insert(0, ref)
                    time.sleep(BUSY_PAUSE)
                    continue
                else:
                    self.give_up(ref, f"HTTP {exc.code}", found)
                    return
            except Exception as exc:
                self.give_up(ref, str(exc), found)
                return
            with self.lock:
                self.load()[ref] = name
                self.save()
            found, unknown = found + bool(name), unknown + (not name)
            log_screen(f"Discogs names: {ref} is " + (f"{name!r}." if name else "unknown to Discogs; left out."))
            if left <= SPARE:
                time.sleep(PAUSE)
        self.arrived = self.about  # the screen shows that text again, with the names
        log_screen(f"Discogs names: done for {self.about}: {found} name(s), {unknown} unknown, in "
                   f"{time.time() - started:.0f} s ({len(self.load())} kept).")

    def ask(self, ref: str) -> tuple[str, int]:
        """(The name, how many look-ups Discogs allows still in its minute)."""
        headers = {"User-Agent": USER_AGENT}
        token = self.token_of().strip()
        if token:
            headers["Authorization"] = f"Discogs token={token}"
        request = Request(f"{API}/{PATHS[ref[0]]}/{ref[1:]}", headers=headers)
        with urlopen(request, timeout=TIMEOUT) as response:
            answer = json.loads(response.read().decode("utf-8"))
            try:
                left = int(response.headers.get("X-Discogs-Ratelimit-Remaining", 0))
            except (TypeError, ValueError):
                left = 0
        return name_of(ref[0], answer), left

    def refuse(self, ref: str, found: int) -> None:
        """Discogs wants a personal access token (or the one given isn't valid): not asked again until it changes."""
        token = self.token_of().strip()
        self.refused_token = token
        if found:
            self.arrived = self.about
        with self.lock:
            left = len(self.wanted) + 1
            self.wanted = []
        log_screen(f"Discogs names: Discogs refused the look-up of {ref} (401 Unauthorized) "
                   + ("with the personal access token given; is it still valid?" if token else
                      "without a personal access token")
                   + f"; {left} name(s) left out. Discogs is asked again once a token is entered or changed (Settings "
                     "> Screen > Discogs personal access token; discogs.com > Settings > Developers > Generate token).",
                   xbmc.LOGWARNING)

    def give_up(self, ref: str, why: str, found: int) -> None:
        self.failed_at = time.time()
        if found:
            self.arrived = self.about
        with self.lock:
            left = len(self.wanted) + 1
            self.wanted = []
        log_screen(f"Discogs names: Discogs couldn't be asked about {ref} ({why}); {left} name(s) left out for now, "
                   f"tried again in {RETRY_SECONDS // 60} min at the earliest.", xbmc.LOGWARNING)

    def save(self) -> None:
        target = self.path()
        os.makedirs(os.path.dirname(target), exist_ok=True)
        with open(target + ".part", "w", encoding="utf-8") as handle:
            json.dump(self.stored, handle, ensure_ascii=False, indent=0, sort_keys=True)
        os.replace(target + ".part", target)
