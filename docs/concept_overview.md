# Incipit (formerly MusicIP): Concept Snapshot

Version: 1.0.88 documentation snapshot  
Base code: 1.0.87

## Purpose

The add-on makes mixes from the currently playing song, from a selected Kodi library song, or from a song discovered through Discovery mode. Radio mode plays an endless mix from a song found by tuning through random snippets.

The core idea: use Kodi for library browsing and playback, the sound engine (sound prints of the whole library, made on this computer) for the songs that sound alike, Character and Intent to keep a mix true to its first song, and keep saved mixes stable and repairable when files are moved or renamed. How a mix is made is in [concept_incipit.md](concept_incipit.md). Until 2026-10-29 a local MusicIP server made the mixes; its code is dormant in `musicip_dormant.py`.

## Current major feature areas

1. Mix generation (the sound engine; Character and Intent)
2. Mix parameter dialog
3. The current mix and saved mixes
4. Mix consistency checking
5. Automatic mix repair
6. Discovery mode
7. Radio mode (tune through snippets, then an endless mix)
8. External playback takeover detection
9. Information dialogs and sidecar metadata

## The first screen

**Generate mix from playing audio**, then what plays, then **Mix mode**, **Radio mode**, **Settings**. Since 2026-10-30 the first screen shows the add-on's state, one of three:

1. **A mix plays** (Kodi's music playlist is mostly the current mix or a saved mix: at least 80 % of the playlist's songs are in the mix and at least 50 % of the mix's songs in the playlist, since "More like this", "Less like this", "Remove from mix" and a tidy-up change the mix but not all of the playlist; findings F42): **Current mix**, or **Playing mix** for a saved mix that is not the current mix. Mix mode then lists the current mix only if it is not the one playing.
2. **A station plays**: **Current station**, with what it plays as its second line, the red playing icon and the station's collage. It opens the station's information; its context menu is every station's (see *Context menus of stations and mixes*): Information, Save as favourite station (a favourite: Station settings... and Rename instead), Scan again and Stop radio. A station exists only while it plays (a stopped one is gone; a favourite starts fresh), so it is never listed in Radio mode, which offers the same actions while it plays.
3. **Neither** (nothing plays, Discovery or the radio's scan plays, or other music): no such entry; the current mix is in Mix mode, first.

On the first screen these entries (Current mix, Playing mix, Current station) have the red playing icon (`icon-playing-red.png`, `PLAYING_ICON`); the current mix in Mix mode has the playlist icon of the saved mixes.

The service redraws the visible first screen or Mix mode when a mix starts or stops playing (whether audio plays and the music playlist's length change; while the radio or Discovery runs, their own redraws follow them).

Mix mode and Radio mode are built alike: each scans random snippets and holds its keepers.

- **Mix mode**: the current mix (when it doesn't play), Discovery mode's actions (Start discovery mode; while it plays: Create mix from current discovery song, Skip, Stop), then **Saved mixes (n)** and **Recent mixes (n)**. Until 2026-10-30 Discovery mode and Saved mixes were entries of the first screen; the old address of the Discovery screen (`action=discovery_mode`, e.g. in a Kodi favourite) opens Mix mode.
- **Radio mode**: Scan stations (while scanning: Pick this station, Skip station, Stop radio; while playing: Scan again, Station information, ...), then **Favourite stations (n)** and **Recent stations (n)**.

The Mix mode entry shows Discovery's snippet as its second line, the Radio mode entry the radio's scan, each with the snippet's artwork as background. A playing station is shown by the Current station entry, not twice.

## The current mix and saved mixes

A new mix is not saved on its own. Each new mix (from the playing song, a library song, Discovery mode, or "Refresh mix") becomes the **current mix**, shown as **Current mix**: on the first screen while it plays, else in Mix mode. It can be played, edited and checked like any mix, and its information is complete, except that it is listed under its seed song only.

The listener decides whether to keep it: **Save mix**, in the context menu of "Current mix" and of each of the mix's tracks, asks for the mix's name, suggesting the seed song's, and lists it under **Mix mode** -> **Saved mixes** (until 2026-10 called "Recent mixes"). A name of the listener's own is kept in the sidecar as `"name"`; cancelling the name leaves the mix unsaved. A saved mix stays the current mix until the next new mix.

A new mix replaces the current mix. The replaced mix is deleted if it was not saved; a saved one stays under Saved mixes. Each new mix has a file of its own (`mix_<seed and size>_<time>.m3u`), so a new mix from the same song never replaces a saved one. `current_mix.json` in the profile folder names the current mix's file; the sidecar of a mix that is not saved yet has `"unsaved": true`. Mixes from older versions have no such key and are saved mixes.

Opening a song's mix from the context menu shows the current mix if it was made from that song (and size), else it makes a new current mix.

## Kodi's context menu and keys

**Create Incipit mix** and **Start Incipit radio** are in Kodi's context menu (`addon.xml`, `context_mix.py`, `context_radio.py`):

- **On any song** Kodi shows (since 2026-12-08, roadmap I56): the library's songs, the songs of a mix's listing and the Now playing entries of a mix or station (the add-on gives them the media type `song`), an entry Kodi queued from a mix's listing (taken by its song), and audio files outside the library in the music windows (by their extension; the seed is the file).
- **On an album, an artist or a genre** of the library (roadmap I57): the seed is its song most typical by sound, the one nearest the centre of its songs' sound prints (`python -m soundprint typical`). The mix or station is that song's, as from its own context menu; a note names the song, and the Mixing or Radio log says how it was chosen. A single song needs no sound engine; when none of the songs has a sound print, a note says so.

The add-on installs a keymap (`special://profile/keymaps/incipit_mix_editing.xml`) for Kodi's Music window and its Now playing playlist. The keys are for quick editing of a mix:

| Key | On a song of a mix's listing | In Now playing | Elsewhere |
|---|---|---|---|
| Del | Remove from mix | a song of the playing mix: removed from the mix, and Kodi removes the entry; any other entry: Kodi removes it | nothing (Kodi binds nothing) |
| m | More like this | Kodi's menu | Kodi's menu |
| l | Less like this | nothing | nothing |
| i, Info | the information of the add-on's entry (a mix, a station), else Kodi's | the same | the same |

A key that finds nothing of the add-on's does what Kodi's own keymap has it do in that window, without a note (findings F67; until 2026-12-08 every such press showed a warning and Kodi's Del and "m" were lost). Ideas for more: roadmap I58 to I62.

## Recent mixes

Since 2026-12-07 (the listener's wish, roadmap I54; the second step after the recent stations, I53, on the same store `recent.py`): the idea is always to be able to pick up where the listener left off. **Mix mode** -> **Recent mixes (n)** lists the mixes played lately, the most recent first: saved mixes and the current mix that wasn't saved alike. (Until 2026-10 "Recent mixes" was the name of what is now Saved mixes.) How many: Settings > Mixing > **Recent mixes to keep** (0 to 50, 10 by default; 0 keeps none).

- **Following a mix.** A mix has no state of its own while it plays, so the service follows the playback: when the playing song changes (and only then) it asks which mix plays, as the first screen does (most of the playlist in the mix, and much of the mix in the playlist; the radio and Discovery don't count), and keeps that mix with the song and the point it has reached; every 30 s it notes the point again. When the mix stops (the player's Stop, after 3 s: songs have short gaps) or other playback replaces it (another mix, the radio, Discovery, a video, songs that aren't a mix), and when Kodi closes, it keeps it once more, as it ended. A mix played from its listing counts as much as one played after it was made.
- **One entry per mix file**, so a mix saved after it played is the saved mix in the list, under its name. An unsaved mix is deleted when the next new mix replaces it (and when Kodi starts), so its entry keeps its songs and sidecar (a snapshot, written with each new song while its files exist) and copies of its collages.
- **Resuming** (a click) plays the mix as it is now (a saved mix may have been tidied up or edited meanwhile) from the song it was playing (by file; when that song has left the mix, the one now in its place) at the point it had reached: from 10 s in, and within 15 s of its end the next song instead. When Kodi starts the song from its beginning anyway, the service seeks to the point once. A mix whose files are gone comes back from its snapshot as the current mix, not saved ("Save mix" keeps it); an unsaved current mix it replaces is deleted, as a new mix would delete it. The mix's history says "Restored from the recent mixes" and "Resumed from the recent mixes", with when and why it had stopped. The mix's listing is shown, as after a new mix.
- **The list.** The playing mix says "Playing now: *song*" and opens its listing; the others "Left off at *song* (2:31) | today 14:05", with "| not saved" for an unsaved one. Context menu: every mix's (below), with **Open the mix**, as a click resumes it; a mix whose files are gone has only Resume, Play (both restore it first) and Remove from recent mixes.
- Everything is in the Mixing log ("Recent mixes: ...").

The recent mixes are kept in `recent_mixes/` in the add-on profile (`index.json`, a snapshot `<id>.json` per mix, copies of its collages); a resumed mix's point waits in `recent_mix_resume.json` until the service has checked that Kodi began there.

## Context menus of stations and mixes

Since 2026-12-07 (the listener's wish, roadmap I55: "as much consistency as possible for all radio station and mix type items"): every station and every mix has the same context menu wherever it is listed, its entries in the same order, each where it applies.

- **Stations** (Current station, Favourite stations, Recent stations): **Resume** (one with a recent session: a recent station, a favourite that has played) · **Play** (a favourite as from its list, else a new station from its picked song) · **Information** · **Save as favourite station** (not a favourite yet; from the recent list without playing it) · **Station settings...** and **Rename** (favourites) · **Scan again** and **Stop radio** (the playing one) · **Remove from favourite stations / recent stations**.
- **Mixes** (Current mix, Playing mix, Saved mixes, Recent mixes): **Resume** (one among the recent mixes) · **Play** (from its first song, then its listing) · **Open the mix** (Recent mixes, where a click resumes) · **Information** · **Save mix** (not saved) · **Checks...** · **Rename** (saved) · **Check consistency** and a saved mix's repair · **Remove from saved mixes / recent mixes**.
- What plays is neither resumed nor started again: it has the playing icon in every list, and a click on it opens it (a station's information, a mix's listing). Only what plays has Scan again and Stop radio. The Info key opens what "Information" opens: a recent station's shows it as it left off ("Last played", "Left off at") instead of "Playing since" and "Now playing".
- **Remove from ...** is the list's own and asks first; removing a recent entry keeps the favourite or saved mix, removing a saved mix deletes its files (the recent mixes keep a snapshot to resume it). Until then a saved mix had "Delete this mix", without asking.
- A click does what the list is for: a favourite plays fresh, a recent entry resumes, a saved or current mix opens its listing (a mix is a folder of songs, a station is not).

## Important current baseline

Version 1.0.87 is the active feature baseline.

The experimental crossfade build 1.0.86 was discarded and is not part of this documentation baseline.

## Mix parameters

A mix is made with a size, a variety (0 to 9) and an artist rule (no artist repeat within N tracks); they are recorded with the mix (`mix_generation_parameters`). Mixes MusicIP made keep its parameters too (style, filter) and are described as MusicIP's.

