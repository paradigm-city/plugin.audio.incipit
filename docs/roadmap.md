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
checks, then fill back with "More like this"; or remake from the seed, I3) or to a station (at once, as any
change of its settings since 2026-11-20).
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
2026-11-12, from the look at caching AI requests (I40–I43): a refill still needs a call to judge its candidates, so
reuse saves the description part of the answer (a few hundred of its ~1,500 output tokens), not the request; the
judging call that would take its place is stricter (I18), so the two go together. A reused description is also what
lets I41's verdicts be reused.

#### I8 · Refills without checks keep the artist rule against the queue

From the notes of 2026-10-29. With the checks on, a refill keeps "no artist repeat within N songs" counted over the
queue's tail; without them, the rule holds only inside the new mix, so an artist can return right after the
previous refill. To verify, then fix (it may be recorded as a finding).

#### I32 · A Radio check moves on when a batch brings almost nothing

From F34 (2026-10-24, closed 2026-10-31). A Radio check examines its batches from the first candidate list and
brings further lists (from the songs that fit) only when that list runs out. When a batch brings almost nothing
(0 or 1 of 18), the check could move on to the next list at once, and a check that keeps choosing too little
could get more batches. Seen with MusicIP's lists; with the sound engine's not so far.

#### I44 · A station's artwork before enough songs have played

From F55 and F56 (2026-11-13). A station's collages come from the songs it has played: the cover collage from 4
readable covers, the wide background from 8. With one song in five or six without a readable cover, a new station
gets its first cover after about 5 songs and its background after about 10, so for half an hour or more the Radio
screen shows the playing song's artist image. A favourite played again replaces its full collage (4 × 4) with the
new session's first, smaller one (2 × 2). Options: draw the first collages from the queued songs too (the songs to
come, which the station has chosen), so a new station has artwork from its start; and let a favourite keep its
fuller pictures until the station's new ones hold as many covers.

#### I48 · Say which setting starves a station or a mix

From the listener, 2026-11-21. A station from a rare seed, set to stay close (drift 0) with low variety, had trouble
refilling: most candidates failed the checks, and refills came back with little or nothing even after the retries
(`no new songs for the station; retrying in … s`). Nothing told the listener; the station just went quiet. The same
can happen to a mix that ends up short.

Idea: when a station (after its retries) or a mix (after its further lists) still finds too few songs, show a
notification that suggests less restrictive settings, and name the one that turned most candidates down. Each
level a candidate can fail at is known to the code already, so a refill or mix could count where its candidates
went:

- **Source**: the sound engine brought no songs, or none new to the station (time window of an Epoch station, the
  station's songs and turned-down songs left out, I34) → more **variety**, or drift for a station.
- **Artist rule**: "no artist repeat within N songs" took them → a smaller window, or artists may repeat.
- **Character**: outside the tolerance → a wider tolerance, or Character off.
- **Intent**: the AI's "doesn't fit" (and "borderline", when not accepted) → **accept borderline** ("outliers"), a
  broader stage of the intent (I38), or another perspective / Intent off.

The notification could open the station's settings ("Station settings...") or, for a mix, say which settings to
change before mixing again. Open: the threshold (how few songs, over how many refills, before it speaks), so that a
station that is merely slow isn't nagged; the counts should also go into the Radio log in full (as the other area
logs). Related: I32 (a check that moves on when a batch brings almost nothing), I38 (a sharp intent passes fewer
songs and runs dry sooner).

#### I50 · More ways to open a favourite

From the listener, 2026-11-21 and 11-23, the options not chosen for I49 (which opens a favourite with 2 songs its
previous start chose and checked in advance). The picked song stays the station's anchor in each (what it is
about, `saved_intent`; the start check's reference; an Epoch station's years; the refills' last-resort seed); only
the opening changes.

- **A · Make the first mix from the opener**: today the first songs are the picked song's mix without the picked
  song, so after the opener the first stretch is much the same each start (at variety 0). The first mix could be
  drawn from the opener instead, judged against the saved description as now.
- **B+ · Recently aired first songs**: also leave out the songs the last starts' first stretch brought, not only
  their openers.
- **C · Rotation**: a favourite collects the songs that proved themselves (passed the start check against the
  saved description, and played to the end) and opens with one of them. Grows with listening; capped, and only
  from songs judged against the picked song's description, so it doesn't wander.
- **D · Where it left off**: the next start seeds from the last session's checked songs, so a drifting station
  carries on. Most radio-like for drifting stations, but the favourite wanders from session to session and needs
  a way back to its picked song.
- **E · Carry over the unplayed songs** (the listener's proposal of 2026-11-23): when the station stops, its last 2
  unplayed songs become the next start's openers. They passed the checks already, and for a station that stays
  close they were judged against the picked song; for a drifting station they were judged against where it had
  wandered, so only those judged against the picked song could be carried over. Set aside for the songs chosen in
  advance, which fit every drift setting and repeat nothing.

The on/off setting "Vary first song" (Radio's and each favourite's, I49) could become a choice between them.

#### I51 · A station's play list as an M3U sidecar

From the listener, 2026-11-28: save what a station has played as an M3U playlist. Today nothing keeps a station's
full play list. Kodi's playlist and the station's queue keep only the last 10 played songs (`RADIO_BACKLOG_SIZE`,
`prune_radio_backlog`); the station's history keeps the last 100 played songs' paths only, without titles, for its
collages (`STATION_HISTORY_SIZE`); `seen` also holds songs that were queued but never played. All of it is replaced
when the next station starts.

The cleanup stays as it is (the listener's decision). Keeping every played song in Kodi's playlist instead would
let a refill that finds nothing fitting walk back hundreds of songs for its seed (`refill_seed_offset`), pulling
the station back to where it was hours ago; make the once-a-second Radio tick read a growing state file and
playlist (`Playlist.GetItems`); and make a jump back in the playlist replay a long stretch before the next refill.

Idea (the listener's): each station keeps its current history in an M3U sidecar, overwritten each time the
station starts. A line (`#EXTINF` with the title) is appended when a song starts to play, so the once-a-second
tick does no more work, and the file holds the whole session, not capped.

Decided by the listener, 2026-11-28:

- **One sidecar per favourite, plus one for an unsaved station.** A favourite's sidecar is overwritten when that
  favourite starts, the unsaved station's when an unsaved station starts; a favourite's last session stays until
  the favourite plays again. (A deleted favourite's sidecar goes with it.)
- **Only the played songs**, not the queued ones.
- **In the add-on's data folder.** A "Save as" option (on the Radio screen) copies it to Kodi's music playlists
  (`special://profile/playlists/music/`, listed under Playlists), named after the station and the date.

Each song written and each save go into the Radio log in full.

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

#### I39 · Epoch: a perspective in time

From the listener, 2026-11-10: music that came out when the seed came out, reflecting the mood of its time, across
genres and countries, with later bands that refer to that time strongly. The concept is in
[concept_epoch.md](concept_epoch.md), with the listener's answers of the same day. In short: Epoch is time, Cultural
is place and lineage (so Cultural can drop "time", which is I37); the songs must come from a time window applied
before the sound engine's search, as I34 leaves out a station's songs, with variety as the reach across genres; the
window is the span the AI states for the seed's sound (short for a short-lived sound, a decade for grunge), ±2 years
when in doubt; a song's year needs F51 first (half the library is on compilations, dated by the compilation); the
profile stays whole (sounding alike can be a strong relation); later songs with a reference get no limit until
testing asks for one; a band's changed sound is another epoch, so the seed's own year counts.

Built on 2026-11-10 (`feature/epoch-intent`): F51 (a compilation song's own year for the AI), the perspective
("Years: …" at the start of its intent, `checks.epoch_span`), and the time window in Radio's search
(`soundprint/years.py`, `main.station_years`), with compilations whose dates can't be trusted left out. Still open:
listening; Epoch for mixes' searches; later songs with a reference; MusicBrainz's dates for songs the library can't
date; then I37. The listener liked the first station (2026-11-10); uncertain years are now taken as borderline,
recordings matched by sound, and F52 is fixed.

### AI requests

From a conversation on 2026-11-12 about caching AI requests for speed and fewer tokens. What the statistics showed
(`usage.db`, 1,649 requests from 2026-10-20 to 2026-11-10, all through the CLI on Opus 5.5 at medium effort): rating
1,015 requests at 10.2 s each, describing 350 at 16.7 s, judging 277 at 16.8 s; 5.8 hours of waiting and $68 of
API-equivalent cost in three weeks. Claude's prompt cache already works: the system prompts are read from it (input
billed fresh: 2 tokens per request), and those reads are about 3 % of the cost. The rest is the answer (55–67 %; for
the checks perhaps half of it thinking) and the message written to the cache (30–40 %; new data each time, written at
1.25 × because the CLI places the cache marker itself). About 640 tokens per request are written anew even when the
same request is sent twice (the CLI's own per-call text). The rating cache hits 64 % (7,981 of 12,519 units). A trial
on 2026-11-12 put the CLI's own start-up at ~1.5 s per request. So the gains lie in asking less (reusing answers) and
in shorter answers, not in Claude's prompt cache. Not possible on the subscription: the Batch API (half price, but
API key only, I24); the CLI has no option for a 1-hour cache lifetime (and only 11 % of rating requests found the
cache cold).

#### I52 · Paused checks stay visible, and a login that does not expire

From F64, 2026-12-03. When Claude Code's login expired, the checks stopped and the only sign was a notification (since F64's fix 20 s, with what to do). The listener had not logged out: the CLI's subscription login has a limited lifetime. Two parts: (1) while the last AI request failed for the account (`STOPS_ALL`), say so where the listener looks anyway: the first screen, the Radio screen ("Checks paused: log in to Claude"), the settings' AI section; cleared by the next request that works. (2) For an always-on box, a long-lived token: the CLI's own error suggests `claude setup-token` and `CLAUDE_CODE_OAUTH_TOKEN`; Kodi passes its environment to the CLI (`cli_environment` removes only the API keys), so setting the variable for Kodi works already but is not documented, and a setting for the token could be offered. A token is a secret: never in the log.

#### I40 · Each request's turns and timings in the statistics

Record from the CLI's answer `num_turns`, `duration_ms` and `duration_api_ms` with each `ai_call` event, and a
fingerprint of the request (system prompt and message) and of each judged track (intent, perspective, track). Then a
week's use shows how often a verdict cache (I41) would hit and where the time goes. 43 % of rating requests read
4,953 tokens from the cache instead of 2,649, which looks like a second turn inside one request (the structured
answer handed back); `num_turns` would tell, and a second turn costs time and tokens. First step before I41–I43.

#### I41 · A verdict cache

The intent check's verdicts kept by (prompt version with perspective, the intent's text, the seed, the track), like
the rating cache keeps ratings. Hits where the intent is word for word the same: a favourite's saved description,
a mix tidied up again, refills that reuse the station's description (I7); a hit skips the track in the request, a
batch of hits skips the request. Only for the intent check: the seed-intent check judges a track with the rest of the
mix as context. How often it would hit is unknown; I40 measures it first.

#### I42 · A leaner CLI start

Start the CLI with `--strict-mcp-config --setting-sources "" --disable-slash-commands` (or `--safe-mode`), so it
loads no MCP servers, settings, plugins or skills of the listener's Claude Code set-up, which the checks never use. In
a trial on 2026-11-12 (six one-word requests, subscription) it saved ~0.3 s of the ~1.5 s start-up per request and
all requests worked on the subscription. Small, but it also keeps a listener's own Claude Code set-up from changing the add-on's
requests.

#### I43 · Effort and model per purpose

The largest speed lever, a trade against quality: most of a request's time is the answer being written. Candidates:
rating at low effort (its answer is nearly all the ratings themselves, so little to gain) and the checks at low effort
(their answers look about half thinking), or rating on Sonnet 5.5 or Haiku 5.5. Needs a listening comparison on the
pilot's mixes first. A rating model change must go into the rating cache's version, or ratings from two models end up
in one property space. Smaller related tweaks: the name note in the message instead of the system prompt, so
describing with and without a name share a cached prompt; larger rating batches (fewer fixed costs per album, but
each request waits longer).

### Kodi integration

From a conversation, 2026-12-08: the listener asked to check the add-on's keys and context menu entries across
Kodi and for more ways to fit into Kodi (findings F67, F68). I56 and I57 were built the same day (under Done).

#### I58 · An "Incipit" submenu with what fits the selected song

Kodi's context menu can nest entries (`kodi.context.item`, a `<menu>` with a label). One "Incipit" entry holding
what applies: Create mix, Start radio, and for a song of the playing mix Remove from mix, More like this, Less like
this; for a song of the playing station Turn down (I60). Keeps Kodi's menu short as entries are added.

#### I59 · Mix keys in the Now playing playlist

With F67 fixed, Del there removes a song of the playing mix from the mix too. "m" and "l" could do More like this
and Less like this there for a song of the playing mix (the songs inserted after it, as I2 describes), and pass on
to Kodi otherwise. Needs I2, so the playlist shows what the mix now holds.

#### I60 · Del on a station's song turns it down

In the Now playing playlist while a station plays, Del (Kodi's own: the entry goes) could also tell the station:
the song counts as turned down (`rejected`), so no refill brings it back, and the station's history says so.
Possibly the station's checks learn from it (what was turned down shapes the next refill's judgement).

#### I61 · Keys and widgets while music plays

- **Keys in the full-screen music screen** (`Visualisation`, `MusicOSD`): on the song that plays, "Remove from mix"
  (and skip), "More like this", for a station "Turn down and skip", "Create mix from this song". Keys free there in
  Kodi's own keymap must be chosen ("m", "l" and "i" are taken: OSD, LockPreset, Info).
- **Home-screen widgets**: Recent mixes, Recent stations and Favourite stations as plugin paths a skin can show as
  widgets (Arctic Fuse, Estuary), so a click on the home screen resumes or starts one. Check that these listings
  are quick and have no side effects when a skin loads them in the background.
- **Kodi favourites**: "Add to favourites" of Kodi for a saved mix or a favourite station (a `RunPlugin` or folder
  path), so they can be started from Kodi's Favourites menu or a remote's shortcut. Related: I50.

#### I62 · Enhanced mix editing

From the listener, 2026-12-08: the keys Del, "m" and "l" were meant for quick editing of a mix ("Remove from mix",
"More like this", "Less like this"), and mix editing as a whole deserves more. Since F67 they act only on a mix's
songs and pass on to Kodi elsewhere. Ideas to make editing a mix quick and safe wherever its songs are shown:

- **The same keys wherever a mix's song is**: in its listing (as now), in Now playing for a song of the playing mix
  (Del since F67; "m" and "l": I59), and on the song that plays in the full-screen music screen (I61).
- **The queue follows every edit** (I2): a removed song leaves Kodi's queue, "More like this" inserts after the
  selected song, so what plays is always the mix as edited.
- **Undo the last edit** (a key and a context entry): the mix's history already records each edit; undo puts the
  removed song back at its place, takes out what "More like this" added.
- **Move a song** within the mix (Kodi's own "u"/"d" in the playlist, MoveItemUp/MoveItemDown, could move it in the
  mix too, and a key in the listing).
- **Feedback**: after a quick edit the focus stays where it was (the listing is redrawn around the selected
  position), and a short note says what changed ("Removed: ...", "+3 like ...").
- **Keys of the listener's choice**: the keymap's keys as settings, for keyboards and remotes without Del, "m", "l".
- **Edits teach the checks**: songs the listener removes count against what the mix is about (as a station's
  turned-down songs, I60), so a tidy-up or "More like this" doesn't bring them, or their like, back.

#### I63 · A station picks up again when its songs play on; Kodi's playlist knows where a song comes from

From the listener, 2026-12-12: they stopped a station, then, with Kodi's playlist still open, simply played its next
song. The station stayed off: no refills, the first screen showed no station, the song was a plain library song.
Two parts:

- **A mark on every queued song.** The add-on queues its songs with a `ListItem` of its own (`xbmc.PlayList.add`,
  `build_mix_playlist_item`), and Kodi keeps a `ListItem`'s properties with the playlist entry. Hidden properties
  would say where a song comes from: `Incipit.Station` (the station's `recent_id`, which every station has from its
  start), `Incipit.Mix` (the mix's cache file), `Incipit.Origin` ("station", "mix", "discovery"). Kodi shows none of
  them; the add-on reads the playing song's with `MusicPlayer.Property(Incipit.Station)`, a skin or the keymap a
  playlist entry's with `ListItem.Property(...)`. To check in Kodi first: that `MusicPlayer.Property` gives back
  properties the add-on set (Kodi documents it for any property of the playing item).
- **Picking up.** While no station plays, the service looks at the playing song once per song: a song marked with a
  recent station's id (or, without a mark, a song of the last station's queue in a playlist that is mostly that
  queue, as `match_playing_mix` tells a playing mix) takes that station up again from its snapshot (recent stations,
  I53). Unlike "Resume" it keeps Kodi's playlist as it is: the station's queue becomes the playlist's entries of that
  station, its position the playing one, and the refills go on from there. A notification says so ("Station ...
  picks up again"); a setting under Radio could turn it off.

Also for mixes: the mark makes "Playing mix" exact (today a share of the playlist's files, `match_playing_mix`), and
Del in Now playing (F67) knows the mix of the very entry. Limits: the marks live in Kodi's playlist in memory only;
a Kodi restart, a playlist saved and loaded again (M3U has no properties) or the same songs queued from the library
come without them, so the match by files stays as the fallback.

Decided by the listener (2026-12-12): a station stopped with "Stop radio" stays stopped ("Stop radio means stop";
it can be resumed from the recent stations); only a station that ended otherwise (the player stopped, other
playback) picks up again, with no time limit after its end. Kept on the roadmap for now.

### Screen

#### I36 · A screen during playback: what plays, and music to discover

From the listener, 2026-11-02. While a mix or station plays and nobody touches Kodi, a full screen shows the
station's or mix's information (name, seed, profile, intent, what is playing and next, the station's events), and
suggests artists and albums that would fit the mix's or station's criteria but are not in the library: "would fit"
(close to the profile and intent) and "could fit" (a step further out, as the variety reaches). Notes:

- The motivation (the listener, 2026-11-29): a picked song that stands out in the library finds few songs like
  it. Favourite 28 ("Spliff - Deja Vu", rock-leaning Neue Deutsche Welle) refilled correctly, every refill checked
  against the picked song, but sounded off: beyond Spliff's own songs the library holds mostly plain synth-pop near
  it. The suggestions show what would fit but isn't there.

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
Since 2026-12-13 (the listener, F72) a long text scrolls instead: one page whose text moves up a line at a time
within the page's time (still 3 s, a line every 1 to 2 s, its end stays 2 s: the listener reads about 0.6 s a
line); only a text too long to scroll by within that time comes in parts of even length, each scrolled by within it
(Depeche Mode's: 5 pages at 15 s, 2 at 60 s, one from 120 s). Many pages put their dots closer together, more than fit beside the kicker a counter ("3 / 20").
The same day, "Opacity of the windows" in Settings > Screen (0 to 100 %, 90 by default): the listener found the
windows solid and wants Kodi's full-screen artwork to come through. (A faint copy of the station's or mix's artwork
behind the window above was tried and dropped: the artwork heads that window already, which is enough.)
Next to it "Opacity of the text and artwork" (20 to 100 %, 100 by default): the headlines, texts, small print,
kickers, page dots and the artwork heading the window above, each at that share of its own alpha.
Both paces go in steps of 5 s, and each page below stays up to 2 s longer at random (`LOWER_JITTER`), so the two
windows never fall into step.
Page turns (the listener, 2026-12-13, after samples of each on a web page): a page came in with a 0.5 s fade after
the old one vanished, which read as a blink. Now two choices, each with "No animation": **Page turn animation**
(fade in, crossfade (by default), fade with a short rise, staggered reveal, rise with accent sweep, crossfade with
slow zoom) and **Colour / fill animation** (highlight wash, the window takes a dark shade of the artwork's colour,
gradient fill with a glow, sheen, breathing edge), and **Transition time** (0.5 to 2 s in steps of 0.1, 0.9 by
default). The window's card stays while its page turns. Kodi can't blend one colour into another, so every effect is
a layer that fades, slides or zooms; Python's controls aren't clipped, so nothing travels across the window (the
sheen fades in place, the slow zoom grows the picture to its size, not beyond). The listener found the page turns
"too fast": none of them played, since Kodi plays "visible" and "hidden" animations only on a skin condition, not on
`setVisible` (F73); every animation is now a conditional one that is always true, which Kodi plays from its start on
a control's first frame. Then an irregular flash above as a page turned (F74): a new page is now added hidden and
shown 0.1 s later, its animations waiting 0.25 s. The screen logs in its own area since 2026-12-13 (Settings > Logging > Playback screen, off by
default; the notes Claude writes for it stay under AI Mix Assist).
Discogs's markup (the listener, 2026-12-14): many descriptions in Kodi's library came from Discogs as Discogs writes
them, names as numbers ("[a251429]", 2,302 of 13,349 artist descriptions), links and formatting. The screen makes
them readable just in time (`discogs.py`), not in the library (a rescrape would bring the markup back; I64): names
that are there kept, numbers as the names Discogs gives for them, looked up only for the text about to be shown and
kept for good (`discogs_names.json`), links, formatting and Wikipedia's citation marks gone. Discogs refused look-ups
without a personal access token (401), so the listener can enter one (Settings > Screen).

Settings and albums from the web (the listener, 2026-12-09, after the prototype was merged into `main`): a new
section **Screen** turns the screen on or off ("Show the playback screen", on by default). Many albums have no
description in Kodi's library; for such an album Claude looks it up on the web (the CLI's WebSearch and WebFetch, no
other tools) and writes a note of 3 to 5 sentences: when and where it was recorded and released, who made it, what it
sounds like, where it stands in the artist's work. Once per album, when the screen first shows a song of it, kept in
`playback_albums.json`; an album it finds nothing reliable about (a compilation of the listener's own) is kept as
such and not asked again. The note's page says where it comes from ("From the web by Claude: AllMusic, Discogs"),
and the window below turns to it when it comes in (11 to 20 s in the first tries). A second switch, "Look up albums
on the web" (on by default), leaves it to Kodi's library. The same day, the pace became settings in that section too
(the listener: everything of this global feature on a page of its own): "Seconds per page above" (5 to 60, 15 by
default) and "Seconds per page below" (15 to 300, 60 by default).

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

#### I45 · main.py split into modules

From writing the integrated documentation, 2026-11-15 (`docs/Incipit_Documentation.docx`, chapters 15 and 23).
`main.py` has 9,672 lines and 544 functions: menus, mixes, Radio, Discovery, repair, metadata, artwork, information
pages and the checks' plumbing in one module, which makes navigation and review hard. Its areas (the section comments,
listed in chapter 15 of the documentation) are natural seams, e.g. saved mixes and repair, metadata cache, Radio
(plugin side), favourites, information window. Kodi only needs `main.py` as the entry point; the service imports it
and would import the new modules instead. A dispatch table for `router()` (434 lines) would come with it.

#### I46 · One module for the helpers shared by the plugin and the service

From writing the integrated documentation, 2026-11-15. 49 functions exist under the same name in `main.py` and
`service.py` (settings, JSON files, JSON-RPC, metadata cache, path keys); `tests/test_shared_helpers.py` keeps the
copies alike. A shared module (Kodi's Python, no side effects on import) would remove the copies.

#### I47 · Docstrings for main.py and service.py

From writing the integrated documentation, 2026-11-15. About 37 % of `main.py`'s and 25 % of `service.py`'s
functions have a docstring (the packages: about half, the important functions all). The documentation's method
catalogue (Appendix A) describes the others from their names only, marked ◦. Docstrings for the longer and
most-called undocumented functions first (chapter 22 of the documentation lists them).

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

### I64 · Write the readable descriptions back into Kodi's library

From a conversation, 2026-12-14. The playback screen decodes Discogs's markup just in time; Kodi's own artist and
album information still shows it. An action could write the cleaned descriptions back (`AudioLibrary.SetArtistDetails`
/ `SetAlbumDetails`) with the Discogs names collected by then. Parked: any rescrape brings the markup back, and
writing into the library is riskier than reading it. The real fix belongs in the artist scraper, which could convert
Discogs's markup when it stores a description.

## Done

### I57 · Mix and radio from an album, an artist or a genre

From a conversation, 2026-12-08 (the listener: "create mix" and "start radio" should work on any music element).
Built the same day on `fix/keyboard-shortcuts` (675bab4). Kodi's context menu offers "Create Incipit mix" and "Start
Incipit radio" on an album, an artist and a genre of the library (`ListItem.DBTYPE`). The seed is the song most
typical of it by sound: the sound engine takes the sound prints of its songs (Kodi's `AudioLibrary.GetSongs` with
`albumid`, `artistid` or `genreid`), and the song nearest their centre (the mean of their normalised vectors) is the
seed (`python -m soundprint typical`, `soundprint.neighbours.typical`). The mix or station is then that song's, as
from the song's own context menu; a note says which song it is, and the Mixing or Radio log says how it was chosen
(how many songs, how many with a sound print, the similarity to their centre). One song needs no sound engine;
none with a sound print says so.

Not done: several seeds at once (a station from an album's character rather than one song), an Intent for a whole
album from its songs' descriptions, Kodi's playlists (smart playlists have no id Kodi's filter takes).

### I56 · Create mix and Start radio on every song

From a conversation, 2026-12-08. Built the same day on `fix/keyboard-shortcuts` (675bab4). The two entries were
offered only where `ListItem.DBTYPE` is `song`: library songs. Now also on the add-on's own songs (a mix's listing,
and Now playing's entries of a mix or station: their `MusicInfoTag` has the media type `song` and the file as URL,
`mark_as_song`), on an entry Kodi queued from a mix's listing (`plugin://...play_track`, taken by its song), and on
any audio file outside the library in the music windows (`!ListItem.IsFolder` with an audio file extension; the seed
is its path when Kodi gives no URL). To verify in Kodi: that the media type adds no unwanted entries of Kodi's own
to the add-on's songs.

### I55 · One context menu for every station and every mix

From the listener, 2026-12-07, after I53 and I54: "The context menus may be inconsistent. Please check. I want as
much consistency as possible for all radio station and mix type items." Built the same day on
`feature/consistent-menus` (from `feature/recent-mixes`). See concept_overview.md, *Context menus of stations and
mixes*, and findings F66 for what differed.

- One builder each: `station_context_menu` (Current station, Favourite stations, Recent stations) and
  `mix_context_menu` (Current mix, Playing mix, Saved mixes, Recent mixes); the same order everywhere.
- New entries where they were missing: Play for every mix (`mix_play`; a recent mix whose files are
  gone: `mix_resume_recent` with `start=1`), Rename for saved mixes (`mix_rename`, also still in Checks...),
  Resume for favourites and saved mixes with a recent session, Information and Save as favourite
  station for a recent station that doesn't play (`radio_recent_info`, `radio_save_recent`).
- A playing favourite or saved mix shows the playing icon; a click on a playing favourite opens its information
  instead of starting it afresh.

Not changed: a click on a favourite plays it, on a saved mix opens its listing (a mix is a folder of songs).

On 2026-12-08 the listener shortened two entries: "Resume where it left off" is **Resume**, "Play from the
start" is **Play** (stations and mixes alike).

### I54 · Recent mixes, resumed where they left off

From the listener, 2026-12-07, as the second step of I53: "the same infrastructure and logic also for mixes", so
the listener can always pick up where they left off. Built the same day on `feature/recent-mixes` (branched from
`feature/recent-stations`), on the store the recent stations use (`recent.py`), in its own folder
(`recent_mixes/`), with its own setting (Settings > Mixing > "Recent mixes to keep", 0 to 50, 10 by default) and
a "Recent mixes (n)" folder in Mix mode after Saved mixes. See concept_overview.md, *Recent mixes*.

How it differs from a station:

- **Knowing that a mix plays.** A station has a state the service's tick updates; a mix has none. The service
  follows the playback (`run_recent_mix_tick`, in memory): only when the playing song changes does it ask which mix
  plays (`match_playing_mix`, as the first screen), so the tick stays light; it keeps the mix with each new song,
  notes the point every 30 s (`note_mix_point`, the index only), and keeps it as it ended when it stops (after
  3 s), when other playback replaces it, and when Kodi closes. A mix played from its listing (Kodi queues the
  listing's `plugin://…play_track` entries) is found too.
- **One entry per mix file** (`recent_mix_id`), so saving it later makes it the saved mix in the list. An unsaved
  mix is deleted when a new mix replaces it, so the snapshot holds its songs and sidecar; resuming one whose files
  are gone restores it as the current mix, not saved (it replaces an unsaved current mix, as a new mix would).
- **Resuming plays the mix as it is now** (tidied up or edited meanwhile) from its song by file, else the song now
  in its place; the point as for stations (10 s, 15 s from the end), with the service's seek when Kodi starts the
  song from its beginning (`recent_mix_resume.json`). The mix's history records "restored" and "resumed".

Not done: the first screen's "Current mix" is unchanged (a resumed saved mix that isn't the current mix shows as
"Playing mix", as before).

### I53 · Recent stations, resumed where they left off

From the listener, 2026-12-07: "keep a log of recently played Radio stations, so that the last playing state can be
restored and resumed", favourites and unsaved stations alike, the number configurable, under Radio mode as "Recent
stations"; a station picked from the list and then saved becomes the saved station there. "The idea is always to
be able to pick up where the listener left off." Built the same day on `feature/recent-stations`; the mixes follow
as I54.

Radio mode lists "Recent stations (n)" next to the favourites (Settings > Radio > Stations > "Recent stations to
keep", 0 to 50, 10 by default; 0 keeps none). Each station has an id of its own (`recent_id`), which it keeps when
it is resumed. Its state is kept in `recent_stations/` in the add-on's data folder (`recent.py`: `index.json`, a
snapshot `<id>.json` per station, copies of its collages): when it starts, with each new song, and when it ends,
however it ends (Stop radio, the player's Stop, Scan again, another station, a mix, other media, Kodi's restart).
The service notes each second how far the playing song has got (`current_seconds`). A click resumes a station: its
playlist (the songs it had queued and its last 10 played) from the song it was playing, at the point it had
reached (from 10 s in; within 15 s of its end, the next song), with the songs it has had (none repeats), what its
checks turned down, its name, history and collages; its settings as they are now (a favourite's own as saved now;
a removed favourite plays on as an unsaved station). When Kodi doesn't start the song at that point, the service
seeks there. The station's history says "Resumed from the recent stations" with when and why it had stopped. A
favourite is listed once, with its latest session: played from the favourites it still starts fresh, and that
session takes its place. Context menu: "Resume where it left off", "Start afresh from its picked song" (a favourite
as from its list), "Remove from recent stations"; the playing station is listed first ("Playing now") and opens its
information. Everything it does is in the Radio log ("Recent stations: ...").

Related: I5 (a station carrying on when its playlist plays again) is covered for the listener's side: a station
that stopped can be resumed from the list, with its checks' verdicts; Kodi playing on by itself after a stop still
doesn't carry the station on. I50 D ("where it left off" for a favourite's fresh start) stays open: the recent
list resumes a session, the favourite still starts fresh.

### I49 · A favourite doesn't always open with the same song

From the listener, 2026-11-21; built the same day on `feature/favourite-openers`, changed on 2026-11-23 on
`feature/advance-openers` (below). A favourite always started
fresh from its picked song, the first song of its first mix, so every start opened with the same song; a real
station is joined somewhere in its programme. Of the options (the others are I50) the listener chose B, "avoid
recent openers", with the last 3 as a fixed value (`RECENT_OPENERS`). Each favourite notes the songs its starts
opened with (`recent_openers`; saving a station notes the song that session opened with). A favourite played from
its list doesn't open with one of its last 3 openers: when the picked song is one of them, the station opens with
the song nearest to it (the picked song's mix, without the picked song, the other recent openers left out), so the
picked song opens every fourth start. The picked song stays the station's song. A station started from a
favourite's picked song opens with it, as the listener picked it. At the listener's wish it is a setting in both
places, on by default: Radio's "Vary a favourite's first song", which a new favourite takes when it is saved,
and the favourite's own "Vary first song" in "Station settings...". See concept_radio_mode.md.

2026-11-23: avoiding the recent openers was not enough. On favourite 29 the song nearest to the picked song
(Donald Fagen, "Planet D'Rhonda") opened unchecked, and the start check found it didn't fit while it played; an
earlier start had opened with the picked song itself from another album (F62). The listener proposed carrying over
the last 2 unplayed songs (I50, E), then choosing a 2-song opening in advance, which fits every drift setting.
Built so: once a favourite's first songs are checked, its start chooses the 2 songs its next start opens with
(the picked song's mix without what this start had and the last 3 starts' openers), judged in the background
against the picked song's description and profile (one AI request per start). The next start opens with them,
so no song plays unchecked; without them (the first time, other Character, Intent or description, a station
stopped too soon) it opens with the picked song. Accepted limitations (the listener): new openers may not be
ready, older ones may still be used.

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
