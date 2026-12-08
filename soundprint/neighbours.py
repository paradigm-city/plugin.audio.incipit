"""The nearest songs to a seed by sound: cosine of the stored vectors, highest first.

A seed that isn't in the store yet (a new song) is analysed on the spot when the model is at hand, and stored.

Songs listed by the caller (a station's played, queued and turned-down songs) are left out before anything is chosen,
so a station's next mix comes from the nearest songs it hasn't had yet; ranks stay those of the whole order by sound.
In the same way a span of years (an Epoch station's time, soundprint.years) leaves out the songs of other times.

For a mix, three rules on top of the order by sound (all optional):
- no artist repeat within `window` songs, as MusicIP's reject size: the seed is the mix's first song, and a song
  whose artist is among the last `window` songs is passed over (an album's songs are often each other's nearest);
  artists are compared as AI Mix Assist compares them (mixassist.cache.artist_key);
- the same song twice (the same artist and title on another album, or a copy, or the same file under another
  spelling of its path: file_key) only once, and never the seed's;
- variety (0 to 9, as MusicIP's setting): how far into the order by sound a mix reaches, and how random it is.
  A mix chooses from the nearest `reach` songs: at 0 half as many again as it holds (TIGHTEST_REACH), so it still
  varies from one time to the next, then each step the same factor deeper, up to the whole library at 9 (a measure,
  such as Character's scale, asks for the nearest songs in order instead: in_order). Each song of the mix in turn is
  drawn at random from those not drawn yet, the nearer the likelier: the song at rank r with a weight of
  1 / r ** power, where power goes from 1 at variety 0 to 0.7 at 9 (draw_power). With 1, the songs spread evenly
  from near to far (about as many from ranks 2 to 4 as from 1,000 to 2,000); below 1, the far songs get more. Near
  and far songs alternate in the mix (at 0, a mix of 75 draws from the nearest 112: still close, seldom the same).
  The draws come before the artist rule, so the spacing holds in the mix as it is; when the rules pass over all of
  them, the mix goes on with the songs further out, nearest first.

Measured on the whole library on 2026-10-29 (153k songs; tools/style_pilot/data/variety_2026-10-29). Genre folders
change from the first songs on (9 to 12 folders among the nearest 100), but for Kraftwerk "Vitamin" the rock and
metal folders sit at ranks 34,000 to 100,000 (folder_ranks_kraftwerk.txt): a mix that only reached the nearest
20,000 with weight 1 / r brought chill, lounge and jazz, hardly any rock (the user's ears; 3% in shape_options.txt).
At 9 now: about 5% of the songs within rank 30, half beyond rank 20,000, rock and metal 18% for Kraftwerk; about 29%
of them fit the seed's profile, against 54% before. The consistency of such a loose mix is then up to AI Mix Assist
(its profile and perspective); in random order it gets far songs among the first candidates, not only near ones.
"""

from __future__ import annotations

import os
import random
from collections import Counter
from typing import Callable, Iterable, List, Optional, Tuple

import numpy as np

from mixassist.cache import artist_key
from soundprint import DEFAULT_SNIPPETS, analysis_version
from soundprint.store import Store
from soundprint.years import MIN_SONGS, SAME_RECORDING, UNCERTAIN_SHARE, Hints, Years, within

Lookup = Callable[[str], Tuple[str, str]]  # path -> (artist, title)
LOOSEST_POWER = 0.7  # the draw weight's power at variety 9
TIGHTEST_REACH = 1.5  # at variety 0 a mix draws from this many times its size (variety 1: about 2.3 to 2.7 times)


def seed_vector(store: Store, seed: str, model_folder: str = "", snippets: int = DEFAULT_SNIPPETS
                ) -> Tuple[Optional[np.ndarray], str]:
    """The seed's vector and where it came from: "stored", "analysed" (just now), or why there is none."""
    vector = store.vector(seed)
    if vector is not None:
        return vector, "stored"
    if not model_folder or not os.path.isfile(seed):
        return None, "not analysed" if os.path.isfile(seed) else "not a local file"
    from soundprint import audio
    from soundprint.model import Model

    info = os.stat(seed)
    windows, length, _how = audio.snippets(seed, snippets)
    vector = Model(model_folder, threads=2).embed(windows)
    store.put(seed, info.st_size, info.st_mtime, analysis_version(snippets), length, vector)
    store.commit()
    return vector, "analysed"


def song_key(details: Tuple[str, str]) -> Tuple[str, str]:
    return details[0].strip().casefold(), details[1].strip().casefold()


def identity(path: str) -> str:
    """A song's path as the add-on compares a station's songs (main.normalize_track_identity)."""
    return (path or "").replace("\\", "/").strip()


# Windows' paths ignore case: "d:\music\a.mp3" and "D:\music\a.mp3" are one file. The store can hold both, the old
# spelling kept when a song was taken over to Kodi's new one (F45), with the same vector (F50).
CASE_BLIND = os.name == "nt"


def file_key(path: str) -> str:
    """The file a path names: its identity, without case where paths ignore it."""
    key = identity(path)
    return key.casefold() if CASE_BLIND else key


def reach(count: int, variety: int, songs: int) -> int:
    """How deep into the order by sound a mix of count songs reaches: TIGHTEST_REACH times count at variety 0, all
    songs at 9, the same factor deeper with each step (never less than at 0)."""
    count = max(1, count)
    top = max(count, songs)
    return min(top, max(round(count * TIGHTEST_REACH), round(count * (top / count) ** (max(0, min(9, variety)) / 9))))


def draw_power(variety: int) -> float:
    """The power in the draw weight 1 / rank ** power: 1 at variety 0, LOOSEST_POWER at 9, evenly between."""
    return 1 - (1 - LOOSEST_POWER) * max(0, min(9, variety)) / 9


def same_recording(row: np.ndarray, to_seed: float, known: np.ndarray, chosen: Optional[np.ndarray]) -> bool:
    """Whether a song (its normalised vector, and its similarity to the seed) is the same recording as the seed, one
    of the known songs (rows) or one already chosen (rows): another edition of it (F62)."""
    if to_seed >= SAME_RECORDING:
        return True
    if len(known) and float(np.max(known @ row)) >= SAME_RECORDING:
        return True
    return chosen is not None and float(np.max(chosen @ row)) >= SAME_RECORDING


def nearest(store: Store, seed: str, count: int, model_folder: str = "", snippets: int = DEFAULT_SNIPPETS,
            details: Optional[Lookup] = None, window: int = 0, variety: int = 0,
            rng: Optional[random.Random] = None, leave_out: Iterable[str] = (), in_order: bool = False,
            years: Optional[Years] = None, span: Optional[Tuple[int, int]] = None, min_songs: int = MIN_SONGS,
            hints: Optional[Hints] = None, distinct_recordings: bool = False
            ) -> Tuple[List[Tuple[str, float, int]], str, dict]:
    """Up to count (path, similarity, rank) triples in the mix's order, the seed itself left out (rank 1 is the
    nearest song); where the seed's vector came from; and how many songs each rule left out ("artist",
    "same_song"; with distinct_recordings also "same_recording": the same recording as the seed, a song of the mix
    or one of leave_out, by sound, SAME_RECORDING, F62), and how many of the songs in leave_out (paths) the store has ("listed"). in_order: the nearest
    songs, nearest first, without a draw. span (with years, by file key): only songs of those years (widened while
    it holds fewer than min_songs, soundprint.years.within), and songs whose year is uncertain up to UNCERTAIN_SHARE
    of the mix (with hints, only those whose sound hints at the window); "outside_years" counts the songs left out
    for it, "years" is the window used, "uncertain" how many uncertain songs the mix has and "uncertain_passed" how
    many more it passed over."""
    left_out = {"artist": 0, "same_song": 0, "listed": 0}
    vector, source = seed_vector(store, seed, model_folder, snippets)
    if vector is None:
        return [], source, left_out
    paths, matrix = store.matrix()
    if not paths:
        return [], source, left_out
    vector = vector / (np.linalg.norm(vector) + 1e-9)
    similarity = np.asarray(matrix @ vector)
    variety = max(0, min(9, variety))
    files = [file_key(path) for path in paths]
    listed = {file_key(path) for path in leave_out}
    leave = np.array([index for index, key in enumerate(files) if key in listed], dtype=np.int64) \
        if listed else np.empty(0, dtype=np.int64)
    left_out["listed"] = int(len(leave))
    # Other editions of the seed and of the listed songs (a compilation's copy of an album song) are the same
    # recording: their sound prints are this near (F62).
    known = np.asarray(matrix[leave], dtype=np.float32) if len(leave) else np.empty((0, len(vector)), np.float32)
    if distinct_recordings:
        left_out["same_recording"] = 0
    unsure: set = set()  # the songs whose year is uncertain, up to a share of the mix
    if span and years is not None:
        inside, unsure, used = within(years, span[0], span[1], keys=set(files), minimum=min_songs, hints=hints)
        outside = np.array([index for index, key in enumerate(files) if key not in inside and key not in unsure],
                           dtype=np.int64)
        left_out.update(outside_years=int(len(outside)), years=list(used), uncertain=0, uncertain_passed=0)
        leave = np.union1d(leave, outside).astype(np.int64)
    most_unsure = max(1, int(count * UNCERTAIN_SHARE))
    # One file under two spellings (F50): it is taken once, in the spelling Kodi knows (the other has no details).
    twins = {key for key, number in Counter(files).items() if number > 1}
    if details is None and not window and in_order and not twins and not unsure:
        take = min(len(paths), count + 1 + len(leave))
        order = np.argpartition(-similarity, take - 1)[:take]
        order = order[np.argsort(-similarity[order])]
    else:
        order = np.argsort(-similarity)  # the rules may pass over many songs
    if seed in paths:
        order = order[order != paths.index(seed)]
    ranks = np.arange(1, len(order) + 1)  # in the whole order by sound
    if len(leave):
        keep = ~np.isin(order, leave)
        order, ranks = order[keep], ranks[keep]
    positions = np.arange(len(order))  # among the songs left to choose from
    if not in_order:
        depth = min(len(order), reach(count, variety, len(order)))
        # weighted draws without replacement (Efraimidis and Spirakis): the key u ** (1 / weight), here r ** power * ln u
        draws = np.random.default_rng((rng or random).getrandbits(64)).random(depth)
        keys = (positions[:depth] + 1.0) ** draw_power(variety) * np.log(1 - draws)
        positions = np.concatenate([np.argsort(-keys, kind="stable"), positions[depth:]])
    seed_details = details(seed) if details else ("", "")
    seen_songs = {song_key(seed_details)} if seed_details[1] else set()
    recent = [artist_key(seed_details[0])]  # the mix's artists so far, the seed first
    taken = {file_key(seed)}  # the files in the mix, the seed first
    mix: List[Tuple[str, float, int]] = []
    chosen: List[int] = []  # the mix's rows in the matrix
    for position in positions:
        index = order[position]
        path = paths[index]
        artist, title = details(path) if details else ("", "")
        key = song_key((artist, title))
        if (title and key in seen_songs) or files[index] in taken or (details and not title and files[index] in twins):
            left_out["same_song"] += 1
            continue
        if distinct_recordings and same_recording(np.asarray(matrix[index], dtype=np.float32), similarity[index],
                                                  known, np.asarray(matrix[chosen], dtype=np.float32) if chosen else None):
            left_out["same_recording"] += 1
            continue
        name = artist_key(artist)
        if window and name and name in recent[-window:]:
            left_out["artist"] += 1
            continue
        if files[index] in unsure:
            if left_out["uncertain"] >= most_unsure:
                left_out["uncertain_passed"] += 1
                continue
            left_out["uncertain"] += 1
        if title:
            seen_songs.add(key)
        taken.add(files[index])
        chosen.append(int(index))
        recent.append(name)
        mix.append((path, float(similarity[index]), int(ranks[position])))
        if len(mix) >= count:
            break
    return mix, source, left_out



def typical(store: Store, paths: Iterable[str]) -> Tuple[str, float, int]:
    """The song most typical of paths by sound (an album's, an artist's, a genre's songs; roadmap I57): the one
    nearest the centre of their sound prints (the mean of their normalised vectors), with its similarity to that
    centre and how many of the paths have a sound print. ("", 0.0, 0) when none has. A path is found as the search
    finds a seed's songs, by its file (file_key), so another spelling of it counts too; each file once."""
    stored, matrix = store.matrix()
    where = {file_key(path): index for index, path in enumerate(stored)}
    chosen, rows = [], []
    for path in paths:
        index = where.get(file_key(path))
        if index is not None and index not in rows:
            chosen.append(path)
            rows.append(index)
    if not rows:
        return "", 0.0, 0
    vectors = np.asarray(matrix[rows], dtype=np.float32)
    centre = vectors.mean(axis=0)
    centre /= max(float(np.linalg.norm(centre)), 1e-9)
    similarity = vectors @ centre
    best = int(np.argmax(similarity))
    return chosen[best], float(similarity[best]), len(rows)
