# Radio Mode Concept

## Goal

Radio mode works like a vintage radio set. You scan through random song snippets, like the scan button of a radio, and once something sounds good you pick that station. From then on, an endless mix plays in full, with no further input.

## Scanning

**Radio mode → Scan stations** starts scanning. It uses Discovery mode's snippet playback: random songs from the Kodi library, each starting at an offset and playing for the excerpt length. Both come from Radio's own settings (Settings > Radio > **Scan stations**: **Excerpt length**, **Start offset into song**; until 2026-10-29 Discovery mode's).

While scanning, the Radio screen offers:

- **Pick this station**: lock onto the snippet that is playing now
- **Skip station**: jump to the next snippet
- **Stop radio**

## Starting from any song

**Start Incipit radio** in Kodi's context menu of a song (next to **Create Incipit mix**) starts a station with that song as seed, without scanning. Since 2026-12-08 on any song Kodi shows (the library's, a mix's, a Now playing entry, an audio file outside the library; roadmap I56), and on an album, an artist or a genre, whose song most typical by sound is the seed (roadmap I57; see concept_overview.md, *Kodi's context menu and keys*). It replaces any Discovery or radio playback, and the library view stays where it is. The Radio mode screen then offers **Scan again** and **Stop radio** as usual.

## Playing

**Pick this station** asks the sound engine for a mix seeded with the current snippet's song, with Radio's own variety and artist rule (or a favourite's), without a dialog. The playlist is replaced by that mix and the songs play in full, starting with the seed song. Labels carry no track numbers.

The service keeps the station running:

- When fewer than 3 songs are left, it requests a new mix seeded from the **last song in the queue**, so the station drifts gradually, like a radio programme. If that mix brings nothing new, it tries the two songs before it. After a failed or empty request it waits a minute before trying again.
- With the checks, each refill adds **Songs per refill** songs (Settings > Radio > Checks; 2 to 10, default 6; since 2026-10-30 a setting, for experiments with drift, before a fixed 6, and until 2026-10-24 8), chosen from the sound engine's 75 suggestions for the last queued song; the station also starts with that many. Small refills let a station meander in small steps, larger ones move in jumps. A change applies from the playing station's next refill (`batch` in its state; Station information shows it; until 2026-11-20 a station kept the value it started with). Without the checks a refill is a mix of the mix size.
- The station follows its settings at once (since 2026-11-20, the listener's wish): Radio's settings (Settings > Radio), or a favourite's own ("Station settings..."). Each tick of the service compares what the station's songs are chosen with (variety, artist rule, Character, drift, Intent, accept borderline, the checks on or off, songs per refill) with what it last followed. On a change, a check under way is stopped at its next step and its result dropped (also what it turned down), and the songs still to come, chosen with the old settings, are marked: they play on while new songs are chosen (a refill starts at once, from the songs that stay, as the marked ones don't count as to come), then leave the playlist, except the playing song and the next one when the playing song is about to end. They no longer count as seen, so a later refill may bring them back if they fit the new settings. Before the check of the first songs is done, that check runs again with the new settings instead. Songs per refill alone changes no songs: the next refill has the new size. The station's history lists each change and the songs that left; its overview shows the settings it follows now.
- A favourite played from its list opens with 2 songs (Narrow) or 5 (Broad) chosen and checked in advance (since 2026-11-23, the listener's wish, roadmap I49; Broad since 2026-11-29; from 2026-11-21 to 11-23 it opened with the song nearest to the picked song instead, which wasn't checked and could be off, as on favourite 29). Once its first songs are checked and no refill is due, a favourite's start chooses the 2 or 5 songs its next start opens with, once, in the background: the picked song's mix without the songs this start had or turned down and without what its last 3 starts opened with (`recent_openers`), judged against the picked song's description and profile as the start check judges (`check_radio_openers`; one AI request per start). The picked song itself is the first of them (unjudged: it fits by definition) when it didn't open one of the last 3 starts and didn't play in this one (since 2026-11-28, the listener's wish: it shouldn't be skipped completely), so it opens about every fourth start. They are kept with the favourite (`next_openers`) with what they were judged with (Character, Intent, accept borderline, the saved description); the next start opens with them, then the picked song's mix without the picked song, and the start check leaves them alone, so no song plays unchecked. Without them (the first time, after another Character, Intent or description, or when the station stopped before they were chosen; songs chosen earlier and not used yet stay) it opens with the picked song. The picked song stays the station's song all the same: what it is about, the start check's reference, an Epoch station's years, the refills' last seed. A setting with three values, Narrow by default: Radio's "Vary a favourite's first song" (Settings > Radio > Stations), which a new favourite takes when it is saved, and the favourite's own "Vary first song" ("Station settings..."); a favourite saved before the setting follows Radio's. Off: "Always opens with its picked song", and nothing is chosen in advance. Narrow: "Opens with a short run of songs close to its picked song" (2). Broad: "Opens with a longer run of songs close to its picked song, and they repeat less often" (5; its last 3 starts' 15 openers are left out, so the start stays near the picked song for longer before it can drift). Songs chosen for one value open the next start at the other too (the first 2 of 5 for Narrow, 2 for Broad until it chooses its own 5). Until 2026-11-29 the setting was on (now Narrow) or off (Off), and a favourite saved then keeps its value. A station started from a favourite's picked song (the listener picked it) opens with it. The station's history and overview say what it opened with and what it chose for the next start; the favourite's information says what its next start opens with and lists its recent openers. Other editions of the picked song (and of any song the station has had) never come (F62).
- The station follows edits of Kodi's playlist (since 2026-11-01, F48): songs taken out leave it and don't come back, a new order is kept, and the next refill comes when the edited playlist runs low.
- What ends a playing station: **Stop** (after 3 s, as songs have short gaps), a song played or queued from the library ("Play", "Queue", "Play next": songs that aren't the station's in its playlist, as its context may be tainted), a mix of the add-on's, other media such as a video (at once), another file playing, and Kodi's restart. Pause doesn't. Kodi plays on with what it has; there is no current station until one is started.
- Songs already played or queued in this session are skipped, so nothing repeats: the sound engine leaves them (and the songs the checks turned down) out before it chooses, so each mix brings the nearest songs the station hasn't had, at any variety (since 2026-11-01; before, a station that stayed close used at least variety 2, roadmap I34).
- With the checks on, songs a check turned down are not checked again while the station plays (decided by the user, 2026-10-24). The station forgets them when it stops, and when its Character or Intent changes, since they might fit then. They can still be queued unchecked when the station would otherwise run dry.
- The playlist keeps the last 10 played songs; older ones are removed.

The Radio screen then offers:

- **Scan again**: go back to scanning; new snippets replace the station, and **Pick this station** locks onto a new one
- **Stop radio**

## Stopping

- **Stop radio** stops playback and clears the playlist.
- The player's **Stop** stops the radio. The service waits 3 seconds before deciding, so the short gap between songs does not count.
- **Pause** pauses as usual; the radio stays on.
- Starting other playback (another album, a mix, Discovery mode) stops the radio without touching the new playback. The service allows 3 seconds after a station starts before checking, while the new station replaces the old one's playback.
- If scanning stops (player stop, other playback), the radio switches off too. The service allows 3 seconds after scanning starts before checking, while the plugin starts the snippets.
- A Kodi restart switches the radio off.

## Recent stations

Since 2026-12-07 (the listener's wish, roadmap I53): the idea is always to be able to pick up where the listener left off. Radio mode lists **Recent stations (n)** next to the favourite stations, the most recent first: favourites and stations that weren't saved alike. How many: Settings > Radio > Stations > **Recent stations to keep** (0 to 50, 10 by default; 0 keeps none, and a lowered value shortens the list).

- **What is kept.** Each station has an id of its own (`recent_id`), kept when it is resumed. Its state is kept (a snapshot) when it starts, with each new song and when it ends, however it ends: Stop radio, the player's Stop, Scan again, another station (picked, from a song, from the favourites or resumed), a mix, other media, Kodi's restart (also after a crash: the state file still says it played). With it, how far the playing song had got: the service notes it each second (`current_seconds`). When it ends, copies of its collages are kept too, as the next station's replace them.
- **Resuming** (a click): the station's playlist is played again, the songs it had queued and its last played ones, from the song it was playing at the point it had reached. A song less than 10 s in starts from its beginning; one within 15 s of its end gives way to the next song. When Kodi starts the song from its beginning anyway, the service seeks to the point (once, within the first 20 s). The station keeps the songs it has had (none repeats), what its checks turned down, its name, picked song, history (with "Resumed from the recent stations" and when and why it had stopped) and collages; its settings are followed as they are now (Radio's, or a favourite's own as saved now), like any change of settings while it plays. Its refills go on from its last queued song, as before it stopped.
- **Favourites.** A favourite is listed once, with its latest session, under its number and name as they are now. Played from the favourites it still starts fresh from its picked song, and that new session takes its place in the list. A station that is resumed and then saved becomes that favourite in the list (the same entry). A favourite removed since plays on as an unsaved station.
- **The list.** The playing station comes first, "Playing now: *song*", with the playing icon; it opens the station's information. The others say "Left off at *song* (2:31) | today 14:05", with their collage (a favourite: its artwork). Context menu: every station's (concept_overview.md, *Context menus of stations and mixes*; roadmap I55): **Resume**, **Play** (a favourite as from its list, an unsaved station as a new station from its picked song), **Information** (the station as it left off), **Save as favourite station** (without playing it; its entry becomes the favourite's), a favourite's **Station settings...** and **Rename**, **Remove from recent stations** (asks first). The favourites list offers Resume too, for a favourite that has played.
- Everything is in the Radio log ("Recent stations: ..."): each station kept, with where it was, what it holds and why; each that leaves the list and why; each resume with its point, how it was chosen and the seek.

The store (`recent.py`) knows nothing of stations: the recent mixes are to use it too (roadmap I54).

## Possible improvements

In [roadmap.md](roadmap.md) (Radio): carry on when the station's own playlist plays again (I5; seen on 2026-10-24: station "Cold Precision Electro" stopped at 13:33 with `player_stop` when Kodi lost its display and audio device; when the device came back at 16:41, Kodi played the remaining two songs and fell silent), a favourite's own songs per refill (I6), describing the seed once on a station that stays close (I7), the artist rule over the queue for unchecked refills (I8).

## Not included

- Radio sessions are not mixes: they are neither the current mix nor listed under **Saved mixes**.
- Radio's own settings (Settings > **Radio**): **Stations** (variety, no artist repeat within N songs, name stations, vary a favourite's first song, recent stations to keep), **Checks** (keep Radio on track, drift, songs per refill), **Character** (tolerance or off), **Intent** (perspective or off, accept borderline) and **Scan stations** (excerpt length, start offset); see [concept_incipit.md](concept_incipit.md). A favourite station keeps its own ("Station settings...").

## State

The plugin and the service share `radio_mode_state.json` in the add-on profile:

- `phase`: `off`, `seeking` (scanning) or `playing`
- `started_ts`: when the radio was turned on (kept across **Scan again**); `tuning_started_ts`: when scanning last started
- `queue`: the station's playlist entries (`file`, `label`)
- `seen`: songs already played or queued in this session (up to 5000)
- `rejected`: songs the station's checks turned down (up to 5000), with `rejected_with`, the Character and Intent they were judged with; removed when the station stops
- `seeds`: the songs that seeded the station's mixes
- `current_*`: the song playing now; `current_seconds`: how far it has got
- `recent_id`: the station's id among the recent stations; `resume_seconds`, `resume_song`: a resumed station's point, until the service has checked that Kodi began there
- `stop_reason`: why the radio stopped (`manual_stop`, `player_stop`, `external_playback`, `startup_reset`, …)

The recent stations are kept in `recent_stations/` in the add-on profile: `index.json` (the list), a snapshot `<id>.json` per station (its state, without what belongs to the playback that ended) and copies of its collages.

While scanning, Discovery mode's own state carries `owner: "radio"`.

While Radio mode or Discovery mode is on, the background search for missing files waits.
