"""What played lately, to pick up where the listener left off: the recent stations (roadmap I53), and the recent mixes
to come (I54) on the same store.

A store is a folder. index.json lists its entries, the most recent first; each entry has an id, its own snapshot file
(<id>.json: everything needed to resume it, which the entry itself is too light for) and its own pictures
(<id>_<stamp>.jpg, <id>_<stamp>_fanart.jpg: copies, as the originals are replaced by what plays next). The store
holds at most as many entries as it is given; the rest leave with their files. Nothing here knows Kodi, so the
plugin and the service share it and the tests can use it on its own. Files are written whole and then swapped in,
as both processes write them.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import time

INDEX = "index.json"
MAX_SIZE = 50  # entries a store can be set to keep
ID_PATTERN = re.compile(r"[A-Za-z0-9_-]{1,64}")
PICTURE_PATTERN = r"{id}_\d+(_fanart)?\.jpg"


def valid_id(entry_id: object) -> str:
    """The id when it is safe as a file name, else ""."""
    text = str(entry_id or "")
    return text if ID_PATTERN.fullmatch(text) else ""


def read_json(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as handle:
            payload = json.load(handle)
    except (OSError, ValueError):
        return {}
    return payload if isinstance(payload, dict) else {}


def write_json(path: str, payload: dict) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    temporary = f"{path}.{os.getpid()}.tmp"
    with open(temporary, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False)
    os.replace(temporary, path)


def entries(folder: str) -> list[dict]:
    """The entries, the most recent first."""
    found = read_json(os.path.join(folder, INDEX)).get("entries")
    return [entry for entry in found or [] if isinstance(entry, dict) and valid_id(entry.get("id"))]


def find(folder: str, entry_id: str) -> dict | None:
    return next((entry for entry in entries(folder) if entry["id"] == entry_id), None)


def snapshot_path(folder: str, entry_id: str) -> str:
    return os.path.join(folder, f"{valid_id(entry_id)}.json")


def snapshot(folder: str, entry_id: str) -> dict:
    """What was kept to resume the entry; {} without it."""
    return read_json(snapshot_path(folder, entry_id)) if valid_id(entry_id) else {}


def save(folder: str, kept: list[dict]) -> None:
    write_json(os.path.join(folder, INDEX), {"entries": kept, "saved_ts": int(time.time())})


def clamp_size(size: object) -> int:
    try:
        return max(0, min(MAX_SIZE, int(size)))
    except (TypeError, ValueError):
        return 0


def remember(folder: str, entry: dict, state: dict | None, size: int, replaces=None) -> list[dict]:
    """Put the entry first, in place of the one with its id and of those replaces(entry) is true for (e.g. an
    earlier session of the same favourite); its snapshot is written when state is given. Entries beyond size leave,
    with their files (size 0: none is kept, this one neither). Returns the entries that left."""
    entry_id = valid_id(entry.get("id"))
    if not entry_id:
        raise ValueError(f"not a valid entry id: {entry.get('id')!r}")
    size = clamp_size(size)
    earlier = entries(folder)
    replaced = [other for other in earlier if other["id"] != entry_id and replaces and replaces(other)]
    kept = [entry] + [other for other in earlier if other["id"] != entry_id and other not in replaced]
    left = replaced + kept[size:]
    kept = kept[:size]
    if kept and kept[0]["id"] == entry_id and state is not None:
        write_json(snapshot_path(folder, entry_id), state)
    if kept or earlier:
        save(folder, kept)
    for other in left:
        remove_files(folder, other["id"])
    return left


def update(folder: str, entry_id: str, **fields) -> dict | None:
    """Change an entry's fields where it is in the list; returns it, or None when it isn't kept."""
    kept = entries(folder)
    entry = next((other for other in kept if other["id"] == entry_id), None)
    if entry is None:
        return None
    entry.update(fields)
    save(folder, kept)
    return entry


def remove(folder: str, entry_id: str) -> dict | None:
    """Take an entry out, with its files; returns it, or None when it wasn't kept."""
    kept = entries(folder)
    entry = next((other for other in kept if other["id"] == entry_id), None)
    if entry is None:
        return None
    save(folder, [other for other in kept if other["id"] != entry_id])
    remove_files(folder, entry_id)
    return entry


def trim(folder: str, size: int) -> list[dict]:
    """Keep the first size entries (the setting was lowered); returns the entries that left."""
    kept = entries(folder)
    size = clamp_size(size)
    if len(kept) <= size:
        return []
    save(folder, kept[:size])
    for other in kept[size:]:
        remove_files(folder, other["id"])
    return kept[size:]


def picture_files(folder: str, entry_id: str) -> list[str]:
    entry_id = valid_id(entry_id)
    if not entry_id or not os.path.isdir(folder):
        return []
    pattern = re.compile(PICTURE_PATTERN.format(id=re.escape(entry_id)))
    return sorted(os.path.join(folder, name) for name in os.listdir(folder) if pattern.fullmatch(name))


def keep_pictures(folder: str, entry_id: str, cover: str, fanart: str) -> dict:
    """Copies of the pictures as the entry's own, under a new name each time (Kodi caches a picture by its path);
    its earlier ones are removed, except one of a kind that has no new picture (a station's new session may have a
    cover collage but not yet the wide one). Returns {"cover", "fanart"}, "" for a kind it has none of; {} when
    nothing was given."""
    entry_id = valid_id(entry_id)
    sources = {kind: path for kind, path in (("cover", cover), ("fanart", fanart)) if path and os.path.isfile(path)}
    if not entry_id or not sources:
        return {}
    os.makedirs(folder, exist_ok=True)
    earlier = picture_files(folder, entry_id)
    stamp = int(time.time() * 1000)
    while any(os.path.exists(os.path.join(folder, f"{entry_id}_{stamp}{suffix}.jpg")) for suffix in ("", "_fanart")):
        stamp += 1
    kept = {"cover": "", "fanart": ""}
    for path in earlier:  # the newest of each kind, kept when there is no new one
        kept["fanart" if path.endswith("_fanart.jpg") else "cover"] = path
    for kind, source in sources.items():
        kept[kind] = ""
        target = os.path.join(folder, f"{entry_id}_{stamp}{'_fanart' if kind == 'fanart' else ''}.jpg")
        try:
            shutil.copyfile(source, target)
        except OSError:
            continue
        kept[kind] = target
    for path in earlier:
        if path not in kept.values():
            try:
                os.remove(path)
            except OSError:
                pass
    return kept


def remove_files(folder: str, entry_id: str) -> None:
    paths = picture_files(folder, entry_id)
    if valid_id(entry_id):
        paths.append(snapshot_path(folder, entry_id))
    for path in paths:
        try:
            os.remove(path)
        except OSError:
            pass
