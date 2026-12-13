# Multi-Instance Sync

> **Configured under** **Settings → Advanced → Multi-Instance Sync → Enable multi-instance sync**

Share your watch progress across multiple Kodi devices. When you watch Episode 5 on one device, all other devices know to queue Episode 6. You can also share EasyTV's settings and your clones, so every device offers the same lists: see [Shared Settings](#shared-settings).

---

## Overview

By default, EasyTV tracks your shows independently on each Kodi device. If you have Kodi in your living room and bedroom, they maintain separate "next episode" lists.

With multi-instance sync enabled, all your Kodi instances share a single database of watch progress. Watch something in one room and pick up right where you left off in another.

### When You'd Want This

- You have Kodi running on multiple devices (living room, bedroom, office)
- You already use a shared MySQL/MariaDB video database for your Kodi library
- You want your "next episode" to be consistent everywhere
- You want the same EasyTV settings and clones on every device, set up once

### When You Don't Need This

- You only use Kodi on one device
- Each device has its own separate library
- You use Kodi profiles to separate users (profiles already have separate settings)

---

## Requirements

| Requirement | Details |
|-------------|---------|
| **Kodi** | 21 (Omega) or later on all devices |
| **Shared Database** | MySQL or MariaDB configured as Kodi's video database |
| **pymysql Addon** | `script.module.pymysql` (bundled with EasyTV) |
| **EasyTV** | The same version on all devices |

> **Important:** Multi-instance sync only works when Kodi is configured with a shared MySQL/MariaDB video database via `advancedsettings.xml`. If you're using Kodi's default SQLite database, this feature is not available.

---

## How It Works

### The Big Picture

EasyTV creates its own database alongside your Kodi video database:

```
Your MySQL/MariaDB Server
  ├── myvideos131          ← Kodi's video library (shared)
  └── easytv_myvideos      ← EasyTV sync data (shared)
```

Every time you watch an episode, EasyTV writes the updated "next episode" to this shared database. Other instances detect the change via a revision counter and refresh their local data.

### Shared Episode Analysis

EasyTV measures each show's episode lengths and stream details (resolution, audio, subtitles) by asking Kodi for every episode's stream information. On a large library that takes a while the first time (for example about 30 seconds for 400 shows). With sync on, the results are stored in the shared database as well, so a new device, or one whose EasyTV data was reset, reuses what another device already measured instead of measuring the whole library again.

- Only shows whose episode count changed are measured again, as without sync.
- Each device also keeps its own copy in its EasyTV data folder. It is used when the database cannot be reached, so an outage does not mean measuring everything again.
- A device that already measured shows adds any the shared copy is missing at its next full refresh (when Kodi starts or after a library scan). Only shows still in its library are added.

### Auto-Detection

EasyTV reads your database connection details directly from Kodi's `advancedsettings.xml`. You don't need to enter any credentials. If Kodi can connect to your shared database, so can EasyTV.

The following paths are checked (in order):
1. `special://userdata/advancedsettings.xml`
2. `special://profile/advancedsettings.xml`
3. `special://masterprofile/advancedsettings.xml`

### Database Strategy

EasyTV tries two approaches for storing sync data:

1. **Preferred:** Create a dedicated `easytv_{kodi_db_name}` database (e.g., `easytv_myvideos`)
2. **Fallback:** If the database user lacks `CREATE DATABASE` permission, EasyTV creates prefixed tables inside Kodi's existing video database

Both approaches work identically. The fallback happens automatically and requires no user intervention.

### Staleness Detection

Each write increments a global revision counter. Before showing data, each instance compares its local revision with the database revision. If they differ, the instance refreshes, re-reading from Kodi mainly the shows whose shared data changed since it last read them. This is an O(1) check that adds virtually no overhead.

---

## Setup Guide

### Prerequisites

1. **Verify your shared database is working.** In Kodi, go to Settings and confirm your TV shows are loaded from the shared MySQL/MariaDB database. If you can see your library, the database is working.

2. **Ensure EasyTV is installed on all devices.** Run the same EasyTV version on every device so they agree on tracking format.

### Enable Sync

On **each** Kodi device:

1. Go to **Settings → Advanced → Multi-Instance Sync**
2. Toggle on **Enable multi-instance sync**
3. Restart Kodi (recommended for first-time setup)

<!-- Capture the Settings -> Advanced -> Multi-Instance Sync panel and drop in as multi-instance-sync-settings.png, then uncomment:
![Multi-instance sync settings](assets/screenshots/multi-instance-sync-settings.png)
-->



### Verify It's Working

After enabling sync and restarting Kodi, check the log for these entries. They are in Kodi's own log, and also in `easytv.log` if debug logging was on when Kodi started (**Settings → Advanced → Debugging → Enable debug logging**; see [Enabling Logs](troubleshooting-and-faq.md#enabling-logs)):

1. Look for these lines (your host and database names will differ):
   ```
   [EasyTV.shareddb] Connected to database | event=shareddb.connect, host=your-db-host, port=3306
   [EasyTV.storage] Using shared database storage | event=storage.init_shared, database=easytv_myvideos
   ```
2. Watch an episode on one device
3. Check that the other device shows the correct next episode

### First-Time Migration

When you first enable sync:
- If this is the first device, EasyTV writes all its current tracking data to the shared database
- If another device has already populated the database, this device syncs from the existing data
- A migration lock prevents two devices from trying to populate simultaneously

---

## Shared Settings

Besides watch progress, your devices can share EasyTV settings: change a setting on one device and the others follow. Two settings are always shared. For all others you choose, per group and per device. The settings of a [clone](clones.md) can be shared too: see [Sharing a Clone's Settings](#sharing-a-clones-settings).

### Always Shared

Two settings decide which episode is "next" for a show, so every device with sync on shares them:

| Setting | Why it has to match |
|---------|---------------------|
| **[Random-order shows](random-order-shows.md)** | These shows get a random episode instead of the next one in order. Two devices with different lists would keep overwriting each other's next episode. |
| **Include positioned specials** | Changes the episode order. A device that includes these specials and one that leaves them out disagree on what comes next. |

### Choose What Else to Share

Open **Settings → Advanced → Multi-Instance Sync → Shared settings...**. The button appears when sync is on.

![The Shared settings window: setting groups, then a copy under its heading](assets/screenshots/dialog-shared-settings.png)

The window has up to three parts, each under its own heading: **Settings** holds the setting groups below, **EasyTV copies** the [clones](#sharing-a-clones-settings) on this device, and **Copies on other devices** the clones only your other devices have. A part with nothing in it is left out.

Every group is off until you turn it on, and a setting is only shared between the devices that have its group on. So turn a group on **on every device that should match**.

| Group | Settings in it |
|-------|----------------|
| **Look and episode list** | Theme, view style, sort order, reverse sort order, limit shows displayed, maximum shows |
| **Show filter** | Use only selected shows, selection method, the selected shows, series and season premieres, the duration filter, hide random-order shows |
| **Random Playlist** | Playlist content and length, repeating shows, episode and movie selection, unwatched episode chance, movie chance, unfinished episodes and movies, resume points, movies from a random point, show info when playing |
| **Playback prompts** | The next-episode prompt, the warning about earlier unwatched episodes, the prompt to continue a playlist, return to EasyTV after playback |
| **Guided questions** | Every setting of the [guided questions](guided-questions.md), including the pre-set genres |
| **When I open EasyTV** | Whether opening EasyTV shows the episode list, plays a random playlist, or asks. This group is for the main add-on; a clone's own launch choice is shared with the clone's other settings |

Select a group to see what turning it on does, before anything changes:

![The settings that change on this device when the group is turned on](assets/screenshots/dialog-shared-settings-preview.png)

- **Other devices already share the group:** this device takes their values. The window lists each setting that changes, with its value now and afterwards. If a video is playing, they change once it has ended, and a notification then says how many settings changed.
- **No other device shares it:** this device's values become the shared ones.

Turning a group off keeps this device's settings as they are. They no longer follow the other devices, and changes you make here are no longer sent. The other devices don't change.

> **Filtering by smart playlist?** The choice to use a smart playlist is shared, but the playlist file is not, because its location can differ per device. Choose the playlist file on each device.

### Common Setups

**Every device the same:** start on the device whose settings you want to keep and turn on all the groups there. Then turn them on on each of the other devices.

**One device looks different:** turn on the groups you want everywhere, but leave **Look and episode list** off on that device.

### Settings That Are Never Shared

| Setting | Why |
|---------|-----|
| Show notification when ready | Chosen per device |
| The smart playlist files for shows and for movies, and whether to ask for a playlist each time | The location can differ per device |
| Auto-generated playlists | Each device writes its own playlist files |
| Debug logging | For finding a problem on one device |
| Enable multi-instance sync | Each device turns sync on itself |
| Custom icon | The image is stored on the device |

A [clone](clones.md) has its own settings, apart from the main add-on's. They can be shared as well: see the next section.

### Sharing a Clone's Settings

If you made the same clone on several devices, for example a "Kids" clone, its settings can be kept the same on all of them. A change to the Kids clone on one device then reaches the Kids clone on the others.

**What you need:**

- The clone on each device, made with the same name. EasyTV names a clone's add-on after the name you give it, and that add-on name is how the devices recognise it as the same clone.
- On each device, the clone on the same EasyTV version as the main add-on there. After you update EasyTV, EasyTV updates its clones by itself within a few minutes (see [Updating Clones](clones.md#updating-clones)); a clone it could not update shows **Update first** in **Shared settings...**, where you can choose **Update** for it.

**Turning it on:** open **Shared settings...**. Your clones are listed under **EasyTV copies**, below the groups, each with the other devices that share it. Select one to see what turning it on changes, the same as for a group, and choose **Turn on**. Do this on every device that should match. In the first minute after Kodi starts, the clone joins at EasyTV's first check of the shared settings, within about a minute, instead of at once.

- **Other devices already share the clone:** this clone takes their values, and a notification names the clone and how many settings changed.
- **No other device shares it:** this clone's settings become the shared ones for every device that has a clone with the same name.

**Sharing a new clone:** when you create a clone with multi-instance sync on, EasyTV asks whether to share it. If your other devices already share a clone with the same name, it asks instead whether to use that clone's settings on this device too: **Yes** takes their settings, and their smart playlist and built-in icon where this device has none chosen, then turns sharing on; **No** leaves the new clone unshared with its own settings. You can turn sharing on or off later in **Shared settings...**.

A clone has a single switch for all its settings; there are no groups. These clone settings are not shared:

| Setting | Why |
|---------|-----|
| The smart playlist files for shows and for movies, and whether to ask for a playlist each time | The location can differ per device |
| Custom icon | The image is stored on the device |
| Debug logging | For finding a problem on one device |

> **Using a smart playlist in a shared clone?** Choose the playlist file on each device. If the devices share a playlists folder, they can all point at the same playlist file. A clone set to a default playlist that has none chosen on this device yet says so when you open it, instead of showing your whole library.

**When a clone change arrives:** a change you save in a clone's settings is sent within a few seconds of closing its settings screen. The other devices pick it up within about a minute, with the same waits for playback and open settings screens as for the main add-on.

**When a clone can't take part:** the window shows **Update first** for a clone on another EasyTV version than the main add-on, and **Disabled** for a clone disabled in Kodi. Until you update or enable it, that clone doesn't send or receive settings. Changes you made to it meanwhile are sent once it can take part again. Select a clone marked **Update first** and choose **Update** to update it from the window; whether it is shared stays as it was. If the clone is open, EasyTV asks you to close it first.

**Turning a clone off or removing it** changes nothing on the other devices: they keep the clone's settings and go on sharing them with each other. A clone you removed is listed again as **Not installed** while other devices share it. If you remove a clone and make it again with the same name, the new clone starts unshared and is shared again only when you answer **Yes** to the question that follows.

### Installing a Clone Another Device Shares

**Shared settings...** also lists the clones your other devices share that this device doesn't have, as **Not installed**, under **Copies on other devices**, after your own clones and in name order. Select one to see the settings it comes with and its add-on id, then choose **Install**. You don't need to restart Kodi.

**What happens:** EasyTV builds the clone from the EasyTV installed on this device, adds it to Kodi as a program add-on, gives it the shared settings, and turns sharing on for it. From then on, a change on one device reaches the others, as for any shared clone. A message says when it is done and what is still left for you to do.

**What comes along:**

- Every setting a shared clone shares (see the table above).
- Its smart playlist, for shows and for movies, but only when that playlist file is in this device's `playlists/video` folder under the same name. Otherwise the clone has no playlist here, and the last message says to choose one in the clone's settings. A clone without its movie playlist uses all movies until you choose one.
- Its icon, when it is one of EasyTV's built-in icons.

**What does not come along:** a custom icon image (the clone gets the default icon), a playlist file this device doesn't have, and the clone's entry in your skin's home menu, which you add yourself (see [Menu Icons](menu-icons.md)).

**What still needs a Kodi restart:** only the clone's settings screen. Until the next Kodi start it may show some setting names as blank, because Kodi loads a new add-on's texts at startup. The clone itself works straight away.

**Right after Kodi starts, or while the database is down:** the clone is installed with the settings shown, and sharing starts within a minute, or once the database can be reached again. The message says so.

**When there is no Install button:**

- **Name in use on this device:** a folder with this clone's add-on id already holds something else on this device, such as another add-on or a folder copied by hand. EasyTV never replaces it. Remove that add-on or folder first if you don't need it.
- **The name has an unclosed bracket**, such as "Kids (TV": Kodi can't reliably start an add-on with such an id. Make a copy with another name on the device that shares it.
- **EasyTV can't reach the shared database** when you select the clone: nothing can be installed until it can. While the database can't be reached at all, clones that aren't installed are not listed.

If an install fails, nothing changes on this device, and you can try again.

### Telling Your Devices Apart

The window lists devices by their Kodi device name, and shows the ones that used the database in the last 30 days. If they all have the same name, change it in Kodi under **Settings → Services → General → Device name**. The new name shows up after that Kodi has restarted.

### What Happens When You Change a Shared Setting

Change the setting on any device and save it as usual. Then:

- **Devices that are on** pick up the change within about a minute.
- **A device that was off** picks it up when Kodi starts, before EasyTV works out the next episodes.
- **A device that is playing a video, or has a settings screen open,** waits. A settings screen here means any add-on's settings dialog, or an add-on's information screen (the one you reach through **Add-ons → My add-ons**). Those screens keep their own copy of the settings, and saving it would undo the change. Once playback ends or the screen closes, the change arrives within about a minute.
- **EasyTV windows already open** keep the old value; the next time you open EasyTV it uses the new one.

When another device adds a show to random order, the other devices show the episode that device picked, so every device has the same next episode for it.

If two devices change the random-order list or the selected shows at about the same time, both changes are kept: a show added on one device and a show added on the other both end up in the list.

A change made while the database can't be reached is sent once it is back, even if Kodi was restarted in between. The same goes for a change made while sync was turned off on this device: it is sent when you turn sync back on. In both cases, if another device changed the same setting in the meantime, that device's change wins and yours is dropped. The log records this as `settings_sync.pending_lost`.

### Turning Sync On for Another Device

The first time a device connects to the shared database, it takes the two always-shared settings from the other devices, replacing its own. If that changes anything, a notification says how many settings changed. If no device has shared them yet, this device's values become the shared ones.

So set these two settings up on the device whose choices you want to keep, and turn sync on there first. The groups stay off until you turn them on in the Shared settings window.

### If the Database Is Down When Kodi Starts

A device that can't reach the shared database at start can't know whether its settings are current. Until it reaches the database, the random-order picks it works out when Kodi starts or after a library scan stay on this device and are not written to the shared database, so they cannot overwrite the next episode another device stored. Its random-order shows may show a different episode from the other devices until then. Once the database answers, the device catches up within about a minute.

---

## Automatic Recovery

### Library Rebuilds

If you delete and rescan your Kodi library, show IDs change. EasyTV handles this automatically:

1. Detects that stored show IDs no longer exist in the library
2. Looks up shows by **title + year** to find their new IDs
3. Migrates tracking data to the new IDs
4. Clears episode lists (episode IDs also change during a rebuild)
5. Recomputes the next episode for affected shows

This process is logged at INFO level. Check the log if you want to verify it worked.

### Orphan Cleanup

On each startup, EasyTV compares stored shows against the current library. Shows that no longer exist in Kodi's library are automatically removed from the sync database, along with their shared episode analysis.

### Connection Recovery

If the database becomes temporarily unavailable:

1. EasyTV enters a 30-second backoff period
2. A warning is logged and local cache is used
3. After the backoff, EasyTV retries the connection
4. When the connection is restored, a full refresh occurs

If the database connection drops during overnight idle (common with MariaDB), EasyTV automatically re-establishes the connection and re-selects the database.

---

## Clearing Sync Data

You can clear all shared sync data if you need a fresh start:

1. Go to **Settings → Advanced → Multi-Instance Sync**
2. Click **Clear sync data...**
3. Confirm the action

This deletes all show tracking data, the shared episode analysis and the shared settings from the shared database, and resets the revision counter. The next service restart will repopulate the data. Each device refills the shared episode analysis from its own copy at its next full refresh, so nothing has to be measured again.

Your settings are not lost: each device still has them, and the groups and clones you turned on stay on. Within about a minute every device joins again, and the first one to do so shares its values. If your devices had different values before you cleared, that first device's values become the ones every device uses.

### When to Clear Sync Data

- After a major library reorganization
- If sync data appears corrupted or inconsistent
- When troubleshooting persistent sync issues
- When switching from one shared database to another

> **Note:** Clearing sync data affects **all** connected devices. Each device will rebuild its tracking data on next restart.

---

## Limitations

| Limitation | Details |
|------------|---------|
| **Clones follow the main add-on's episodes** | [Clones](clones.md) have no background service of their own: they use the next episodes the main add-on tracks. Their settings can be shared, see [Sharing a Clone's Settings](#sharing-a-clones-settings). |
| **Requires shared MySQL/MariaDB** | SQLite (Kodi's default) doesn't support multi-device access. |
| **pymysql required** | The `script.module.pymysql` addon must be available. It's bundled with EasyTV but must be importable. |
| **One-way episode tracking** | Sync shares which episode is "next". It doesn't sync Kodi's watch status, which is handled by Kodi's own shared database. |

---

## Troubleshooting

### "pymysql not available"

EasyTV shows a dialog saying pymysql is missing.

**Solution:**
1. Check that `script.module.pymysql` is installed in Kodi
2. It should be installed automatically as a dependency of EasyTV
3. If missing, install it manually from the Kodi addon repository
4. Restart Kodi

### Database Unavailable After Enabling Sync

EasyTV falls back to local mode with a warning in the log.

**Check:**
1. Verify Kodi can access the shared database (your library loads normally)
2. Check `advancedsettings.xml` exists and contains `<videodatabase>` with `<type>mysql</type>`
3. Check the log for specific error messages:
   ```
   [EasyTV.shareddb] WARNING: Database unavailable, backing off
   ```
4. Verify the database server is running and accessible from this device

### Devices Not Syncing

One device updates but others don't reflect the change.

**Check:**
1. Multi-instance sync is enabled on **all** devices
2. All devices point to the **same** MySQL/MariaDB server and database
3. All devices are running the same EasyTV version
4. Check logs on each device for `Using shared database storage` (should appear) vs `Using window property storage` (means sync isn't active)

### "Next Episode" Differs Between Devices

Devices show different next episodes for the same show.

**Check:**
1. Compare random-order show selections and the "Include positioned specials" setting. Sync keeps them the same, but a device that is playing or has a settings screen open waits before taking a change (see [What Happens When You Change a Shared Setting](#what-happens-when-you-change-a-shared-setting)).
2. If one device still differs after a minute with nothing playing and no settings screen open, check its log for `settings_sync.check_error` or `Database unavailable`.
3. If settings match, try clearing sync data and letting devices repopulate

---

## Related Pages

- **[Installation](installation.md):** Setting up EasyTV
- **[Settings Reference](settings-reference.md):** Multi-instance sync settings
- **[Clones](clones.md):** Making clones, and what each one keeps of its own
- **[Random-Order Shows](random-order-shows.md):** Must match across devices
- **[Troubleshooting](troubleshooting-and-faq.md):** More troubleshooting tips
