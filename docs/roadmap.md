# Roadmap

Where the add-on could go next: ideas that are not built (yet), collected in one place. The numbers say nothing
about the order in which they will be built. Problems in the code are in [findings.md](findings.md); this file holds
what could be added or changed.

How this file is kept up to date:

- Each idea has a permanent number (I1, I2, …). New ideas get the next free number; numbers are never reused.
- Each idea says where it came from (date; the listener, a test, a conversation or a concept doc) and what is known
  about it. The concept docs may hold the longer reasoning; the idea links to it.
- **Open** ideas wait to be picked up; **Parked** ideas were looked at and put aside, with the reason. A built idea
  moves to **Done** with the commit; a rejected one stays under **Parked**, saying why.

Collected on 2026-10-31 from the concept docs (*Ideas kept for later* in concept_incipit.md, *Deferred*, *Known
gaps* and *Next steps* in concept_ai_mix_assist.md, *Later ideas* in glossary_ai_mix_assist.md, *Possible
improvements* in concept_radio_mode.md), from the notes of earlier sessions and from conversations not written down
before.

## Open

### Mixes

#### I1 · Ordering a mix by sound

From the listener, 2026-10-29. Sort a mix (new and saved ones) by the sound engine's distances: **interpolation**
(the shortest path from the seed), **circle** (the shortest round trip back to the seed), **contrast** (the largest
smallest step; proposed instead of "maximise chaos", which as a sum would ping-pong). Later: a **bridge** from the
seed to a chosen song, **sets**, **arcs** of one profile value (energy rising and falling), and a **map** of a mix's
path on two main axes. The artist rule stays a constraint and the seed stays first. Proposed first step: "Sort
mix..." on saved mixes with the first three, plus a setting for new mixes. Open questions: sort in place or as a new
saved mix; what "chaos" should mean. MusicIP's own order was never good (it jumped between clusters), which is why
finished mixes are judged at drift 0 (concept_ai_mix_assist.md, *Drift*).

#### I2 · "More like this", "Less like this" and "Remove from mix" update Kodi's queue

From a conversation, 2026-10-30. The three edits change the stored mix, but while the mix plays, Kodi's play queue
keeps the old songs: removed songs still play, inserted ones only play after the listing is opened again. Since F42
the first screen still counts the edited mix as playing. The edits could change the queue the same way (remove,
insert after the selected song), without stopping the song that plays.

#### I3 · Rebuild a mix instead of patching it

From concept_ai_mix_assist.md (*Next steps*, *Known gaps*), 2026-10-17. When more than a third of a mix fails the
checks, the tidy-up plan marks it `rebuild_suggested`, but nothing acts on it. In such a mix the mix's median is
inflated and the relative threshold catches fewer misfits. A rebuild would make the mix anew from the seed.

#### I4 · Mix from a prompt

From concept_ai_mix_assist.md (*Deferred*), 2026-10-15. The reverse way: from a description to a seed to a mix. The
AI rates the prompt on the 8 values; the closest rated albums and descriptions are seed candidates; the AI picks
the album and its most typical track; the sound engine mixes; the checks hold the mix to the prompt, which becomes
its description "in your words". Catch: only rated music can be found (2026-10-15: about 19 % of the albums);
remedy: rate the whole library in small portions in the background. Next step: a spike with 3 or 4 prompts showing
the top seed candidates.

#### I33 · Mix recipes

From the listener, 2026-10-31. Worked out in [concept_mix_recipes.md](concept_mix_recipes.md) (draft). A
**recipe** is a named set of the settings that shape a mix or a station: Source (variety, no artist repeat),
Character (tolerance, or off), Intent (perspective, or off; accept borderline), the mix size, a station's drift and
songs per refill (which covers I6); not the seed. Example: a maximally wide source, filtered only through the
emotional intent (variety 9, Character off, Intent Emotional).

Factory recipes come with the add-on, the listener's own are saved from any mix, station or favourite ("Save as
recipe...", without the seed). A recipe can be applied to an existing mix (rework: narrow down with the new
checks, then fill back with "More like this"; or remake from the seed, I3) or to a station (from its next refill).
Five decisions are still open; see the concept.

### Radio

#### I5 · Carry on when the station's own playlist plays again

From the listener, 2026-10-24 (concept_radio_mode.md, *Possible improvements*). After the radio has stopped (e.g.
`player_stop` when Kodi lost its audio device), Kodi can go on playing the station's songs still in the playlist
while the radio adds nothing; to the listener it looks like a station that stopped refilling. Options: when playback
resumes on the stopped station's playlist (same files, same order), carry on with the station; or at least say in a
notification that the station has ended. Since 2026-11-01 a station records why it ended (`player_stop`,
`songs_added`, `mix_started`, `other_media`, `external_playback`, `manual_stop`): only a stop would carry on, the
others ended it on purpose (F48). The end forgets the songs the checks turned down (`rejected`); a station that
carries on would have to keep them.

#### I6 · A favourite station keeps its own "Songs per refill"

From a conversation, 2026-10-30. "Songs per refill" (2 to 10) is a Radio setting; a station keeps the value it
started with. A favourite could keep its own value with its other settings ("Station settings..."), like variety
and drift, so a drift experiment can be saved with the station.

#### I7 · A station that stays close describes its seed once

From a conversation, 2026-10-30. A station that stays close seeds every refill from the same song, and every refill
asks the AI again what that song is about. The description from the start (or the favourite's saved one, F44) could
be reused for refills from the same seed, which saves one AI request per refill. Not changed so far: the new
description per refill is also what lets a drifting station move.

#### I8 · Refills without checks keep the artist rule against the queue

From the notes of 2026-10-29. With the checks on, a refill keeps "no artist repeat within N songs" counted over the
queue's tail; without them, the rule holds only inside the new mix, so an artist can return right after the
previous refill. To verify, then fix (it may be recorded as a finding).

#### I32 · A Radio check moves on when a batch brings almost nothing

From F34 (2026-10-24, closed 2026-10-31). A Radio check examines its batches from the first candidate list and
brings further lists (from the songs that fit) only when that list runs out. When a batch brings almost nothing
(0 or 1 of 18), the check could move on to the next list at once, and a check that keeps choosing too little
could get more batches. Seen with MusicIP's lists; with the sound engine's not so far.

### Sound engine

#### I9 · Sound prints in step with Kodi's library

From the listener, 2026-10-28; the planned fix of F36. Adds and deletes in Kodi's music library are picked up as
they happen: `onNotification` AudioLibrary.OnUpdate / OnRemove (and onCleanFinished), new songs analysed as a list
of paths (no walk over every file), removed songs pruned, a low-priority run with prune at startup, and the search
leaves out stored songs Kodi doesn't list. This also removes the old spellings of paths kept since F45.

#### I11 · A faster search

From the notes of 2026-10-28. With 153,000 songs the matrix (vectors.npy, about 314 MB float32) makes a search take
about 0.9 s, and about 4 s for the first one after many new songs. Options: keep the matrix as float16 (half the
reading), or a resident helper process that keeps it loaded, instead of a new Python process per search.

#### I12 · Fewer snippets for a slower box

From the trials of 2026-10-27 and the target hardware (an always-on, quiet box). 3 snippets instead of 6 halve the
analysis time (about 16 h instead of 31 h for 153,000 songs on this PC) at about the same quality of the AI's
verdicts (cos 0.983 to the whole song instead of 0.995). A setting for a Raspberry Pi or similar.

#### I13 · Intro and outro windows

From the listener, 2026-10-27. Whole songs have natural fades at the start and the end; AudioMuse's whole-song mean
includes those windows, mid-song snippets never do. DCLAP leans on a window's first ~50 ms (a 200 ms fade changes a
window as much as 1 snippet instead of 6). Check how much intro and outro windows shape the whole-song vector, and
whether snippets should include or avoid them.

#### I14 · Other sound models

From the trials of 2026-10-25 and the licence check of 2026-10-27. Self-supervised models (MuQ, MERT) as a later
comparison with DCLAP, judged by CPU-only speed on this PC. If DCLAP's AGPL licence ever matters, its CC0 teacher
(LAION CLAP, HTSAT) is the fallback: free to bundle, but 5 to 6 times slower.

#### I16 · The set-up stops when Kodi closes

From a conversation, 2026-10-31 (F46). The analysis stops when Kodi closes; the set-up (pip and the model download,
a few minutes) still finishes on its own. It could follow Kodi's process as the analysis does. Rare.

### Character and Intent

#### I17 · Acoustic, electric, electronic

From concept_ai_mix_assist.md (*Known gaps*). The listener rejected Crosby, Stills & Nash, Isabelle Mayereau and
The Doors from an electronic mix as "acoustic, not electronic, handmade". *Making* only tells played from
programmed. Candidate: a *sound* value (acoustic, electric, electronic) instead of or next to *making*.

#### I18 · The intent check reads the intent as a summary

From concept_ai_mix_assist.md (*Known gaps*), 2026-10-24. Judged against the stated intent alone (later batches,
replacements), songs get stricter verdicts than in the call that stated it (Steve Vai and Tigran Hamasyan for
Machacek). Candidate: tell the intent check that the intent summarises the seed, not a checklist to tick off.

#### I19 · Longer descriptions

From concept_ai_mix_assist.md (*Next steps*). Album descriptions have 15 words; about 40 would keep later context
features possible without rating everything again.

#### I20 · Context tags

From concept_ai_mix_assist.md (*Deferred*). 2 to 4 tags per album from a fixed list of about 30 settings or scenes
(late night, road trip, club…), compared by overlap. The first step if listening shows "right values, wrong world"
misses.

#### I21 · MusicBrainz genres as a rating hint

From concept_ai_mix_assist.md (*Deferred*). Community-voted genres fetched by the album, a cleaner hint for the
rating than the genre tag; often missing for obscure music. Worth a pilot comparison.

#### I22 · The folder as a signal

From concept_ai_mix_assist.md (*Deferred*). In a library sorted into genre folders (as this one: `#hardrock`,
`#electronica`, …), the folder distance could be a signal, behind a setting. Not general.

#### I23 · Seed weights for narrow libraries

From concept_ai_mix_assist.md (*Deferred*). Seed weights measure "unusual within this library"; in a narrow library
the values that define the listener's taste become ordinary and lose weight. Remedies: measure against a fixed,
genre-balanced reference, and raise the weight floor (e.g. 0.5).

#### I24 · Running Claude with an API key

From concept_ai_mix_assist.md (*Build decisions*, 2026-10-14). The checks run through the Claude Code CLI on a
Claude subscription, and the add-on removes `ANTHROPIC_API_KEY` from every call so the subscription is used. An API
key as an alternative route would give the checks to listeners without a subscription (README, *Prerequisites*);
the costs per mix would have to be shown (the statistics already count tokens).

#### I37 · Cultural: the scene, not the whole tradition

From the listener, 2026-11-04. Cultural can make a station like an edited radio show of the 70s and 80s, but it is
at times too broad: station 19 ("Swaggering Seventies Hard Rock", Legs Diamond, "I Think I Got It", 1977; Character
Close) put late-70s American hard rock next to early Motörhead, whose background is quite another one.

Why, from the station's stated intent: it describes the whole tradition, not the seed's place in it. Every quality
also fits Motörhead: "American and British hard rock tradition of the 1970s and 80s", "made between about 1975 and
1986 … analog, guitar-driven, before grunge", "denim-and-leather crowds" (a British phrase, Saxon's), and Fastway,
Fast Eddie Clarke's band after Motörhead, among the reference artists. Its "Not:" names music the sound engine
hardly brings (punk and new wave, post-punk, 2000s indie), not the near neighbours that do come. And the rule lets
in "roots, successors, kindred scenes" as well. So the check has nothing to tell an LA club band on its way to the
arenas from a London band out of Hawkwind, the biker scene and punk's audience. Candidates:

- The intent names what sets the seed's scene apart from its neighbours: the city or country and its circuit (clubs,
  labels, radio), the audience and its subculture, the lineage on both sides, the attitude (polish and showmanship,
  or speed, noise and defiance).
- "Not:" names the nearest scenes that sound alike, the ones a sound-alike search brings (here NWOBHM, Motörhead's
  speed and noise, LA glam), rather than far-off kinds.
- Reference artists only from the seed's own scene, no band that merely shares a member with it.
- Measure on station 19's songs, as the perspectives were tested (concept_ai_mix_assist.md, *Listening
  perspectives*): Motörhead should become an outlier, UFO and Montrose should stay.

The same may hold for the other perspectives (an emotional or technical intent can describe the family, not the
seed); I38 makes the breadth a choice.

#### I38 · How sharp an intent is: three stages

From the listener, 2026-11-04 (after I37). How broad or sharp each perspective judges, in three stages, which may
be three prompts. Thoughts:

- The stages could be rings around the seed, the same idea for every perspective. Cultural: *sharp* the seed's own
  scene, place and years and its peers; *clear* the same tradition and era; *broad* the lineage with roots,
  successors and kindred scenes (today's rule). Technical: the same craft and level, the same family of craft,
  shared basics. Emotional: the core and its colour, the core in any colour (today), the core in part. Functional
  and lyrical alike.
- A stage changes both calls: how specific the stated intent is (I37: what sets the seed apart, "Not:" the near
  neighbours) and the judging rule. The stated intent is kept with the station (`saved_intent`), so a changed stage
  states it again.
- Next to the other controls: "Accept borderline" already widens the verdicts (broad might take borderline, sharp
  only fits, so the two might become one); Character's openness (Focused to Adventurous) is the profile's breadth,
  this is the intent's; drift moves the station away from its seed, which works against a sharp intent. Stated in
  one place, the station's settings, with a favourite keeping its own, as the other station settings do.
- Supply: a sharp intent passes fewer songs; a station may run dry sooner and spend more AI calls (I32), so a sharp
  station may need the search to reach further (variety) and the leave-out list of I34 matters more.
- Names: not Character's (Focused, Close, …). For example Broad, Clear, Sharp; or by what they mean for cultural:
  Lineage, Tradition, Scene.
- Test as I37, with the three stages on the same songs, and on a seed from each perspective.

### Screen

#### I36 · A screen during playback: what plays, and music to discover

From the listener, 2026-11-02. While a mix or station plays and nobody touches Kodi, a full screen shows the
station's or mix's information (name, seed, profile, intent, what is playing and next, the station's events), and
suggests artists and albums that would fit the mix's or station's criteria but are not in the library: "would fit"
(close to the profile and intent) and "could fit" (a step further out, as the variety reaches). Notes:

- Where it shows: the listener's wish is that it fits into Kodi, perhaps as a music visualisation. Kodi's
  visualisations are compiled add-ons (C++), which a Python add-on can't be; but Kodi's full-screen music screen,
  where the chosen visualisation runs and the skin shows the song over it, is the place. As Artist Slideshow does
  (installed here; Arctic Fuse shows its pictures there), the service publishes what to show as window properties
  (`Window(Home).Property(Incipit.…)`) for skins that take them up, and lays a screen of its own over the
  visualisation for skins that don't. Kodi's screensaver is off during audio playback by default
  (`screensaver.disableforaudio`, on here), so a screensaver (`xbmc.ui.screensaver`) would need that switch turned
  off; the full-screen music screen needs nothing.
- The suggestions come from Claude, as the checks do: from the profile, the intent and its perspective, and the
  artists playing; judged as a DJ would, from the music's intent, not by popularity. Left out what Kodi's library
  has (artists and albums, compared as the artist rule compares them); every album checked against MusicBrainz, so
  nothing invented is shown (I21 uses MusicBrainz too). One call per mix or station, kept with it.
- The screen shows one kind of information at a time and rotates through whatever kinds are built (the listener's
  wish, 2026-11-02): the mix's or station's information; its history (a mix's edits, a station's events); its
  context, emotional and cultural (the era, the scene, what the music stands for; written by Claude from the profile,
  intent and perspective, once per mix or station, perhaps in the same call as the suggestions); and the
  suggestions. New kinds join the rotation as they come.
- One suggestion at a time (the listener's wish, 2026-11-02: time to take it in), with its cover, why it fits and
  "would" or "could fit".
- Open: the pace. Each panel needs time to be read; perhaps each stays about a minute and the rotation runs through
  them within a song, a song change starting with the next suggestion. And the overlay at the bottom or down one
  side.
- Every suggestion shown is kept (the listener's wish, 2026-11-02), so it doesn't come again and can be reviewed
  later: a "Suggestions" folder in the add-on, newest first, each with "would" or "could fit", why, and the station
  or mix it came from (which can be played again); the listener takes out what isn't for them. One that later turns
  up in the library (after Kodi's library scan) is marked so. With everything kept, the screen needs no key to keep
  one.
- Cover art from the Cover Art Archive, shown, not stored in the add-on.
- The look (the listener's wish, 2026-11-05): modern and engaging, like a news feed or a well-made blog.

Prototype, 2026-11-05, on `feature/playback-screen` (`playback_screen.py`, run by the service's tick): a feed down
the right side of the full-screen music screen, below the skin's clock. One story in front in a large card (a
picture, a kicker in the skin's highlight colour, a headline, a few lines, when), the two shown before it as small
cards below; a new song brings "Now playing" to the front, then the stories rotate every 45 s. Stories so far: now
playing, the station ("On air": its name, intent and picked song) or the mix (its name, intent and facts), the
latest on the station or mix, up next. Only while a station or a mix plays, and only on that screen.
Tested in Kodi with Arctic Fuse 3: the feed shows, rotates, leaves with the screen and comes back with it, and goes
when the service stops; keys work as always. Learned on the way:

- The controls are laid onto Kodi's window (`Window(12006).addControls`), not a dialog, so they take no keys.
- Kodi removes such controls only through the Window object that added them; removed through another one, they
  stayed on the screen. And they outlive the service that added them: the service removes them when it stops, but
  if it is killed they stay until Kodi restarts.
- `ControlImage` takes no `colorDiffuse=None` ("argument 7 must be str").
- Fonts are the skin's (font10 to font45); how many characters fit a line differs between skins (TITLE_CHARS,
  BODY_CHARS are measured on Arctic Fuse), and a text box doesn't clip: a longer text runs over the next one.

The listener's look at it, 2026-11-05: the place (upper right), the dark, slightly transparent cards fit and keep
clear of the skin's info and seek bar. Changed after it: the stories rotate every 20 s while testing (a setting
later, I36's open pace); a new song brings every card up to date, the small ones too; and the checks' judgement is
harvested (the listener's wish): "Why this song" (Character's description of the song's album or track, what it shares
with the station's or mix's profile and where it lies apart, in the dimensions' words; whether it passed the
station's checks, with Character's and Intent's settings), "The station's sound" or "The mix's sound" (the profile
in words) and "Turned down" (a song the last check turned down, with Intent's or Character's reason). Intent keeps
no verdict for a song that fits (only reasons for borderline and outliers), so "Why this song" can only say that it
passed.

Next: the window properties for skins, the context and suggestions from Claude, a setting to turn it off (and one
for the pace), and how it looks in Estuary.

Two windows instead of a feed (the listener, 2026-11-06). "Rotating" meant one window whose content changes in
turn, not cards moving down. And nothing about what the listener will not hear: no songs the checks turned down or
took out (the "Turned down" story goes). The concept:

- Upper window, "On air": what is played, in turns: the song (cover, title, artist, album, year); why it is here
  (the AI's description of it, what it shares with the station's or mix's profile, that it passed the checks); the
  station or mix (name, collage, intent); its sound (the profile in words); what comes next. A new song starts it
  again with the song.
- Lower window, "Context": beyond what is played, in turns, at its own slower pace: the cultural background, the
  era and the scene of the music (written by Claude, kept per station or mix, and per artist where it can be
  shared); how the station came about and moves (picked song, drift); its refills: from which song, how many
  songs added, which (what will be heard, not what was left out).
- The two never change at the same moment; each change is a fade within the window, with a small marker of the
  turn (dots). Open: where the suggestions go (they are music not in the library, not played, but meant to be heard
  later), and the pace of each window.

The listener's answers (2026-11-06): the suggestions go in the window below, and into a Suggestions folder, which
needs a workflow of its own (what gets there and how, how it is processed, how the listener edits it); pages turn
every 15 s above and every 60 s below (settings later); the context notes are written when the screen is first
shown for a station or mix, the cheaper way. Built the same day: the two windows, a page at a time with dots (drawn
as pictures, `tools/make_dot.py`, tinted: the listener's wish, as characters they need a font that has them), fixed
heights so the one below stays put, never both changing within 5 s; the window above starts again with each song;
the window below shows Claude's notes (background, era, scene: one request per station or mix, in a thread of its
own, kept in `playback_context.json`; a favourite station keeps its notes), the station's journey (picked song,
drift) and its last refill (what was added), a mix's story. "Turned down" is gone.

The window below also shows the artist's and the album's description from Kodi's library (the listener, 2026-11-07;
`MusicPlayer.Property(Artist_Description)` and `Album_Description`), first among its pages. A long one comes in parts
that fit the window, split at its paragraphs (short ones share a part; a long paragraph at its sentences, a long
sentence at a word: nothing is cut off), each part a page ("From Kodi's library · 2 of 5"). A new artist turns the
window to its description, a few seconds after the window above changed; the same artist's next song goes on where
it was. Depeche Mode's description in this library (3,676 characters) makes 22 parts, 22 minutes at a page a minute.

Suggestions workflow, a draft to settle with the listener:

1. What gets there: Claude proposes artists and albums for a station or mix, "would fit" or "could fit", each with
   why (perhaps in the same request as the context notes). Each is checked: not in Kodi's library (artist and album,
   compared as the artist rule compares them), found in MusicBrainz (else dropped: nothing invented), not suggested
   before (whatever became of it).
2. Shown: one at a time among the pages below, with its cover from the Cover Art Archive. Every suggestion shown is
   kept; one never shown is not.
3. Kept: artist, album, year, the MusicBrainz ids, would or could fit, why, the station or mix it came from (name,
   seed), when it was shown, and its state.
4. Processed in a Suggestions folder: "New" (not looked at yet), "Wanted" (the listener's list), "In the library"
   (found by Kodi's library scan later, with the date; a station can start from it), "Not for me" (kept so it
   doesn't come again; hidden unless asked for). In the context menu: want it, not for me, play the station or mix
   it came from, information (why, where from, the MusicBrainz page).
5. Edited by the listener: their verdicts teach the next requests (what was wanted and what was not for them,
   passed to Claude as examples), and a list of the wanted ones can be exported (a text file) for buying or
   streaming elsewhere.

### Housekeeping

#### I25 · GitHub Actions on Node.js 24

From a conversation, 2026-10-30. The workflow's `actions/checkout@v4` and `actions/setup-python@v5` target Node.js
20, which GitHub retires; for now GitHub runs them on Node.js 24 with a warning. Move to `checkout@v5` and
`setup-python@v6`.

#### I26 · MusicIP out of the add-on's description and the README's version notes

From a conversation, 2026-10-31. addon.xml's description still ends with "Formerly MusicIP, whose server made the
mixes until 2026." (Kodi shows it on the add-on's page). The README's version notes 1.0.88 to 1.0.101 repeat
CHANGELOG.md and are partly out of date; a link to the changelog could replace them.

## Parked

### I15 · The worker processes watch their parent

From a conversation, 2026-10-31 (F46). When the analysis's main process ends, its workers end by themselves after
the song in hand (a broken pipe) or at once when idle; tested. An explicit watch of the parent in each worker would
end them at once. Small gain; not needed so far.

Tested again on 2026-11-05: an analysis of 400 songs into a data folder of its own, its main process (and the
environment's launcher above it) ended by force after 10 songs, its 4 workers left alone. One worker ended within
3 s, the other three within 10 s, each after the song in hand; none stayed. Parked: an explicit watch would only
save those seconds.

### I10 · A library health check for songs listed twice

From a conversation, 2026-10-31 (F45). A scan of a lower-cased folder made Kodi list about 3,850 songs twice, under
`D:\` and `d:\`; Kodi's library clean doesn't remove them, because Windows finds the files under both spellings.
The add-on could find songs whose paths differ only in case, show them, and offer to remove the spelling that is not
the music source's. Changing Kodi's database needs care: a dry run first, a backup, Kodi's own JSON-RPC where it
can do it.

Checked on 2026-11-05: no longer a problem here. Kodi's library (read only) lists none of its 155,556 songs under
two spellings, and all 14,198 folders as `D:\`; the only file listed more than once is a CD image with a cue sheet
(4 tracks in one `CDImage.ape`), as it should be. Both databases were repaired by hand on 2026-11-04 (backups
`MyMusic83.db.before-repair.bak` and `sound.db.before-repair.bak`): Kodi lists 155,553 songs instead of 159,370, and
the sound store has no row left under an old spelling (155,804 rows instead of 174,272). The add-on that lower-cased
the folders is fixed. Parked: worth building only if it happens again; the search takes a file once whatever its
spelling (F50).

### I27 · A relation map of artists

From the suggestion engine concept, 2026-10-25 (concept_suggestion_engine.md). Candidates from how the library's
artists relate (members, solo work, collaborations, scenes, influences, as AllMusic's "related artists" do) instead
of by sound. Parked on 2026-10-26 for the sound engine, which found the right world in the trials; kept as a
possible second source next to it, e.g. for an artist's own circle.

### I28 · Sound words for little-known music

From the pilot of 2026-10-29. Albums the AI doesn't know get a guessed description; the idea was to ground it in
words from the sound print (from LAION's CC0 text tower). Parked: the listener's ears showed the AI's errors there
came from intent read from the names, which F38 fixed by marking such songs "little known".

### I29 · Colour vector

From concept_ai_mix_assist.md (*Deferred*). An embedding of the album's description (about 384 numbers) to compare
context without names. Parked: needs a model Kodi can't run, likely encodes genre again, and the intent check covers
the same ground.

### I30 · A language rule

From concept_ai_mix_assist.md (decided 2026-10-18). A sung track in another language than the seed's counts as a
miss, from a per-album language label asked of the AI. Not built: no mix so far was spoiled by a language jump.
Revisit if listening shows it.

### I31 · Slider labels by library percentiles

From concept_ai_mix_assist.md (*Build decisions*). Placing the labels of value sliders by the library's
percentiles. Only needed for advanced sliders, which are not built.

## Done

### I35 · Analysis priority and workers

From a conversation, 2026-11-01 (after F47); the priority changed the same day in b9ccaa3 on
`feature/analysis-priority-and-workers`. Measured live on this PC (i3-10100: 4 cores, 8 logical CPUs) with Kodi
playing, the analysis at idle priority: 4 workers x 2 threads used about 47% of the machine, the machine as a whole
about 72%; 0.50 s per song. Very low or normal I/O priority gave the same rate (0.51 and 0.50 s per song; the
library is on a SATA SSD). An earlier run that day took 0.81 s per song while other work (test runs, a browser) took
the CPU, which idle priority gives way to entirely.

Priority: the analysis and the set-up now run below normal (behind Kodi, which plays at normal priority, but no
longer behind every other program), a search at normal priority (a mix waits for it; ahead of the analysis). The
I/O priority stays very low.

Workers: the same 400 songs (339 folders) analysed with each set-up in turn, below normal, into data folders of their
own, Kodi running:

| Workers x threads | s per song | machine busy | analysis |
| --- | --- | --- | --- |
| 4 x 2 | 0.37 | 65% | 55% |
| 6 x 2 | 0.37 | 83% | 72% |
| 8 x 1 | 0.38 | 85% | 71% |
| 5 x 2 | 0.50 | 83% | 56% |
| 6 x 1 | 0.59 | 81% | 56% |
| 4 x 2 again | 0.51 | 76% | 46% |

The first three ran under the same conditions: more processes took more CPU but analysed no faster; the 4 cores
are busy with 4 x 2 already, and the second thread of a core adds next to nothing here. In the last three a browser
at normal priority took up to 14% of the machine, so they compare only with each other (4 x 2 repeated: 0.51 s).
The default stays at CPU threads / 2 workers with 2 threads each, the quietest of the fastest.

### I34 · A station's search leaves out the station's songs

From a conversation, 2026-11-01; built the same day on `feature/radio-unheard-search`. A station that stayed close
drew its mixes at variety 2 or more (`RADIO_STAY_CLOSE_MIN_VARIETY`), overriding a lower variety set by the
listener: when no song of a station had passed a check yet, every refill asked the sound engine about the picked
song again, at variety 0 that gave the same 75 nearest songs each time, and the station's songs were filtered out
only afterwards, so the station ran dry. Now a station's mixes pass its played, queued and turned-down songs to the
search (a file of paths, `neighbours --leave-out`), which leaves them out before it chooses: each mix comes from the
nearest songs the station hasn't had, at any variety, and the floor is gone. Variety 0 draws at random too (decided
in the same conversation, for mixes and Radio alike): from the nearest 1.5 times the mix's size, the nearer the
likelier, so two stations or two mixes from the same song differ (on the real library: 54 of 75 songs shared, in
another order). Character's fixed scale still takes the nearest songs in order (`--in-order`).
