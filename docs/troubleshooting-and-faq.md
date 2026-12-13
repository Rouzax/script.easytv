# Troubleshooting & FAQ

Common issues, solutions, and frequently asked questions about EasyTV.

> **Reading this on the TV?** The first entry in EasyTV's settings, **Manual and help**, shows a QR code that opens this manual on your phone.

---

## Common Issues

### "EasyTV Service is not running"

The background service must be running for EasyTV to work.

**Solution:**
1. Go to **Settings → Add-ons → My add-ons → Services**
2. Find **EasyTV** in the list
3. Ensure it shows as **Enabled**
4. If disabled, click to enable
5. Restart Kodi

**If still not working:**
- Check Kodi's log for service startup errors
- Ensure EasyTV is properly installed (not just extracted)
- Try reinstalling from the zip file

---

### Empty Episode List

The browse list shows no shows.

**Possible causes and solutions:**

| Cause | Solution |
|-------|----------|
| Service still scanning | Wait for "Database analysis complete" notification |
| No unwatched episodes | Add some unwatched content to your library |
| Show filter too restrictive | Disable "Use only selected shows" or select more shows |
| Duration filter excluding all | Disable duration filter or widen the range |
| Smart playlist has no matches | Check your playlist rules in Kodi |

**Quick test:**
1. Go to Settings → Shows → Show Filter
2. Disable "Use only selected shows"
3. Go to Settings → Shows → Episode Duration
4. Disable "Enable duration filter"
5. Refresh the episode list

---

### "EasyTV is still populating with shows"

The service hasn't finished its initial scan.

**Solution:** Wait for the scan to complete. A notification appears when ready.

**Taking too long?**
- First run calculates episode durations (one-time cost)
- Large libraries on slow storage take longer
- Network-attached libraries are slower than local
- Check that Kodi isn't doing a library update simultaneously

---

### Episodes Not Marking as Watched

Episodes you watch don't update in EasyTV.

**Check Kodi settings:**
1. Go to **Settings → Player → Videos**
2. Find "Minimum percentage watched" (default 90%)
3. Ensure you're watching past this threshold

**Check library updates:**
- Verify your library is updating properly
- Try a manual library update: **Context menu → Update Library**

**Check playback source:**
- Playback must be from your Kodi library (not external sources)
- Streaming addons may not update library status

---

### Wrong Episode Shown

EasyTV suggests an episode you've already watched, or skips one you haven't.

**Possible causes:**

| Cause | Solution |
|-------|----------|
| Watch status incorrect in Kodi | Manually correct via Kodi's library |
| Episode numbering mismatch | Verify your files match Kodi's database |
| Multiple versions of same episode | Remove duplicates from library |
| iStream or streaming content | These may not report watch status correctly |

**To verify:**
1. Open the show in Kodi's library (not EasyTV)
2. Check episode watch status
3. Manually mark episodes watched/unwatched as needed
4. Refresh EasyTV's list

---

### Random Playlist Has No Content

Playlist generation finds nothing to add.

**Check these settings:**

| Setting | Issue | Solution |
|---------|-------|----------|
| Playlist content | Set to wrong type | Match your content (TV, movies, or both) |
| Episode selection | "Unwatched only" but all watched | Change to "Both" or "Watched" |
| Movie selection | Same issue for movies | Adjust selection setting |
| Show filter | Too restrictive | Widen filter or disable |
| Smart playlist | No matches | Edit playlist rules |
| Duration filter | Excluding all shows | Disable or adjust range |

---

### The Questions Found No Shows

[Guided Questions](guided-questions.md) shows "No shows match your answers." with **Adjust answers** and **Cancel** after you finish answering, but only when at least one question is set to **Ask**.

This means your combined answers, layered on top of your existing show filter, episode selection, and premiere settings, leave nothing to offer. It's not an error: narrow enough answers (an avoided genre plus a strict rating plus a short episode length, say) can rule out every show.

**What to do (when questions were asked):**

- Choose **Adjust answers** in the dialog. This returns you to the first **Ask** question with everything you already picked still selected, so you can loosen just the answer that's too strict rather than starting over.
- Turn on **Show result counts** (Settings → EasyTV → Guided questions) so each answer option shows how many shows it would leave, making it easier to spot which answer is the one narrowing you down to zero.
- Choose **Cancel** to close the questions and cancel the launch instead.

**If every question is Pre-set or Skip:** there is nothing asked, so no dialog appears. EasyTV launches straight into Browse Mode or Random Playlist with zero candidates, and that mode shows its own normal empty-result screen instead. Review your **Pre-set** values (Settings → EasyTV → Guided questions): a combination of presets can silently leave zero shows the same way an answered question can. Switching a suspect question to **Ask** temporarily brings back the result counts, which make it easier to find the one that's excluding everything.

**If this happens on every launch:** check that your regular settings (show filter, episode selection, smart playlist) aren't already close to zero shows on their own; the questions can only narrow further, never widen, so a near-empty starting set will hit zero with almost any answer.

---

### Slow Performance

EasyTV is sluggish on your device.

**For Browse Mode:**
1. Enable **Settings → Browse Mode → Performance → Limit shows displayed**
2. Set **Maximum shows** to 10-15
3. Use **Card List** view style. Posters, Big Screen, Split View, and Showcase pull and render more artwork per item.

**For Random Playlist:**
- Playlist building takes a few seconds. This is normal.
- Larger libraries take longer
- Partial prioritization adds some overhead

**General tips:**
- Ensure your Kodi library is well-maintained
- Remove duplicate entries
- Consider local storage vs network for better speeds

---

### New Clone Is Disabled

After creating a clone, EasyTV says that Kodi did not enable it.

**Solution:** The clone is complete, only switched off. Go to Kodi's **Settings → Add-ons → My add-ons → Program add-ons**, select the clone, and choose **Enable**. If it isn't listed yet, restart Kodi first. EasyTV does not ask to share a clone Kodi did not enable: once it is enabled, you can turn sharing on in **Shared settings...**.

---

### Clone Won't Update

After updating EasyTV, a clone still shows old behavior.

**Solution:**
1. Launch the clone
2. Accept the update prompt when it appears
3. A progress dialog shows the update steps
4. Restart Kodi when prompted

**If no prompt appears:**
- The clone may already be updated
- Try uninstalling and recreating the clone

---

### Smart Playlist Not Working

EasyTV doesn't seem to filter by your smart playlist.

**Verify playlist location:**
- Must be in `special://profile/playlists/video/`
- File extension must be `.xsp`

**Verify playlist type:**
- TV show filter requires `type="tvshows"`
- Movie filter requires `type="movies"`

**Test in Kodi:**
1. Go to **Videos → Playlists**
2. Open your playlist
3. Verify it shows expected content
4. If empty in Kodi, the rules need adjustment

**"No smart playlist is chosen on this device yet":** EasyTV is set to filter by a default playlist, but no playlist file is chosen on this device. The playlist file is never shared between devices, so after turning on sync for the Show filter group, or sharing a clone, choose it on each device under **Settings → Shows → Show Filter → Choose playlist file...**.

---

### Duration Filter Not Working

Shows outside your duration range still appear.

**Possible causes:**

| Cause | Solution |
|-------|----------|
| Duration data not cached | Wait for service to complete analysis |
| Show has no stream metadata | These shows are excluded when filter is active |
| Invalid settings (min > max) | EasyTV warns and disables filter |
| Filter was just changed | Refresh the list or restart service |

**Note:** Duration is calculated from video file stream metadata. Shows without this data (some streaming sources) will have duration=0 and be excluded when filtering.

---

### Multi-Instance Sync Issues

If you're using [multi-instance sync](multi-instance-sync.md), these are the most common problems.

#### Database Unavailable

**Symptoms:** Log shows `Using window property storage` instead of `Using shared database storage`. Sync is silently inactive.

**Solutions:**
1. Verify Kodi can access the shared database (your library loads normally)
2. Check `advancedsettings.xml` has `<videodatabase>` with `<type>mysql</type>`
3. Ensure `script.module.pymysql` addon is installed
4. Check the database server is running and reachable from this device

#### Devices Not Syncing

**Symptoms:** You watch on one device but the other still shows the old next episode.

**Solutions:**
1. Confirm multi-instance sync is enabled on **all** devices
2. Verify all devices connect to the **same** database server and database name
3. Check logs on each device. Look for `Using shared database storage`.
4. Random-order shows and positioned specials are always shared between devices. A device that is playing, or has a settings screen open, takes another device's change only once playback ends or the screen closes.

#### A Setting Changed by Itself

**Symptoms:** An EasyTV setting has a different value than you gave it on this device, for example the theme, or shows appeared in or disappeared from your random-order list. You may also have seen a notification such as "Look and episode list: 3 changed to match your other devices".

**Cause:** With multi-instance sync on, the setting is shared, and someone changed it on another device. Random-order shows and "Include positioned specials" are always shared. Other settings are shared if their group is on in **Settings → Advanced → Multi-Instance Sync → Shared settings...**; that window also shows which devices share each group.

**Solution:**
- To give this device its own value, open **Shared settings...**, turn the group off, and then change the setting. The two always-shared settings can't differ while sync is on.
- To change it everywhere, change it on any device that shares the group; the others follow within about a minute.

#### A Shared Setting Doesn't Arrive

**Symptoms:** You changed a setting on one device, but another device keeps its own value.

**Solutions:**
1. Open **Shared settings...** on both devices and check that the group is on. It has to be on on each of them.
2. Read the line at the top of that window. If it says a received change waits, stop the video and close any settings or add-on information screen on that device.
3. If it says the shared database can't be reached, see [Database Unavailable](#database-unavailable).
4. Check that the setting can be shared: see [Settings That Are Never Shared](multi-instance-sync.md#settings-that-are-never-shared).

#### A Clone's Settings Don't Arrive

**Symptoms:** You changed a clone's settings on one device, but the clone with the same name on another device keeps its own values.

**Solutions:**
1. Open **Shared settings...** on both devices and check that the clone is listed and **On** on each of them. A clone made with a different name is a different clone. A clone made with an older EasyTV whose name ended in a dot, such as "Kids.", can't be shared and is not listed: remove it and make it again.
2. If the clone shows **Update first**, select it there and choose **Update**, or open the clone and choose **Update**. If it shows **Disabled**, enable it under **Add-ons → My add-ons**. Right after an EasyTV update, a clone can be on the old version for a minute or two until EasyTV updates it; in the [log](#log-file-locations) that shows as `settings_sync.clone_paused` with `reason=other_version`, followed by `settings_sync.clone_resumed` once it syncs again.
3. Close the clone's settings screen: a change is sent after the screen closes.
4. Check that the setting can be shared: see [Sharing a Clone's Settings](multi-instance-sync.md#sharing-a-clones-settings).

#### A Clone From Another Device Can't Be Installed

**Symptoms:** In **Shared settings...**, a clone your other devices share has no **Install** button, or is not listed.

**Solutions:**
1. **Not listed:** check that the window's status line says "Connected". Clones that aren't installed are listed only while the shared database can be reached, and only when another device shares the clone (its switch is **On** there).
2. **Name in use on this device:** something else on this device already has the clone's add-on id. See [Installing a Clone Another Device Shares](multi-instance-sync.md#installing-a-clone-another-device-shares).
3. **A message about an unclosed bracket:** make a copy with another name on the device that shares it, and share that one instead.

#### pymysql Missing

**Symptoms:** A dialog appears saying "pymysql not available" and sync disables itself.

**Solution:** Install `script.module.pymysql` from the Kodi addon repository. It's normally installed as an EasyTV dependency, but may be missing if you installed EasyTV manually.

---

### A Title Shows a � Symbol

An episode title, show title, plot, genre or file path in EasyTV shows the replacement character `�`.

**Why it happens:** that text is stored in the Kodi video library with a character that is not valid UTF-8, typically an accented letter (such as é) saved in an older encoding, often from an NFO file or an old scrape. EasyTV deliberately shows `�` in its place, because handing that text back to Kodi unchanged would crash Kodi. This is protection, not a bug, and playback of the episode is unaffected.

**Find the affected item:**
1. Enable debug logging: **Settings → Advanced → Debugging**, then enable **Enable debug logging** (the Debugging group only appears at the Advanced or Expert settings level; see [Enabling Logs](#enabling-logs))
2. Restart Kodi (EasyTV reads your whole TV library when it starts, so a restart makes it read every title again with logging on)
3. Search `easytv.log` for `jsonrpc.invalid_utf8` (locations are in [Log File Locations](#log-file-locations))

Each line names the field (`field=`), the item's ids (`episodeid=` for an episode, `tvshowid=` for the show) and its title (`item=`). The ids only appear when the library response includes them. For example:

```
2026-10-03 10:23:41.029 [DEBUG] [EasyTV.data] Invalid UTF-8 replaced in library text | event=jsonrpc.invalid_utf8, method=VideoLibrary.GetEpisodes, field=result.episodes[0].plot, episodeid=812, tvshowid=4, item=Pilot
```

This means the plot of the episode "Pilot" holds the bad character.

**Fix it:**
1. Correct the text in Kodi (edit the episode's or show's information) or in the NFO file it was scraped from
2. Refresh that episode or show

After that the `�` disappears.

---

## Debug Logging

For diagnosing complex issues, enable detailed logging.

### Enabling Logs

1. Go to **Settings → Advanced → Debugging**. The Debugging group is hidden at the **Basic** and **Standard** settings levels; switch the level button at the bottom left of the settings dialog to **Advanced** or **Expert** first.
2. Enable **Enable debug logging**
3. Reproduce the issue
4. Check the log file

The setting takes effect as soon as you close the settings dialog; Kodi does not need a restart. Turning it off stops writing to `easytv.log` but keeps the file.

### Log File Locations

| Platform | Path |
|----------|------|
| **Windows** | `%APPDATA%\Kodi\userdata\addon_data\script.easytv\logs\easytv.log` |
| **Linux** | `~/.kodi/userdata/addon_data/script.easytv/logs/easytv.log` |
| **macOS** | `~/Library/Application Support/Kodi/userdata/addon_data/script.easytv/logs/easytv.log` |
| **LibreELEC** | `/storage/.kodi/userdata/addon_data/script.easytv/logs/easytv.log` |
| **OSMC** | `/home/osmc/.kodi/userdata/addon_data/script.easytv/logs/easytv.log` |

### What Gets Logged

| Level | Content | Where it lands |
|-------|---------|----------------|
| **ERROR** | Operation failures, exceptions | Kodi log, and `easytv.log` when debug logging is enabled |
| **WARNING** | Recoverable issues | Kodi log, and `easytv.log` when debug logging is enabled |
| **INFO** | Lifecycle events (service start, scans, playback) | Kodi log, and `easytv.log` when debug logging is enabled |
| **DEBUG** | Detailed diagnostics | `easytv.log` only, and only when debug logging is enabled |

### Log Format

```
2026-12-06 09:38:45.456 [DEBUG] [EasyTV.service] Shuffle started | shows=[157]
2026-12-06 09:38:50.026 [INFO ] [EasyTV.service] Refreshing show after unwatched | event=library.refresh_unwatched, show_id=157, episode_id=1714
```

Each line includes a timestamp, the level, the module name (e.g. `service`, `data`, `playback`, `ui`), and a message followed by structured key=value context after the `|`.

### What to Look For

- **ERROR** entries indicate failures.
- **WARNING** entries indicate recoverable issues.
- Timestamps help correlate with when problems occurred.
- Module names indicate where issues happen.

### Reporting Bugs

When reporting issues:
1. Enable debug logging
2. Reproduce the issue
3. Copy relevant log sections
4. Include:
   - What you expected to happen
   - What actually happened
   - Your EasyTV version
   - Your Kodi version
   - Relevant log entries

---

## Frequently Asked Questions

### General

**Q: Does EasyTV work with Kodi 20?**
A: No. EasyTV requires Kodi 21 (Omega) or later.

**Q: Does EasyTV modify my library?**
A: No. EasyTV only reads from your library. It never modifies shows, episodes, or watch status except through normal Kodi playback.

**Q: Can I use EasyTV with multiple profiles?**
A: Yes. Each Kodi profile has separate EasyTV settings and data.

**Q: Does EasyTV work with streaming addons?**
A: Partially. EasyTV tracks library content. Streaming addons may not update library watch status, so tracking may be incomplete.

**Q: Can I use EasyTV on multiple Kodi devices?**
A: Yes! With [multi-instance sync](multi-instance-sync.md), your watch progress stays in sync across all devices. Requires a shared MySQL/MariaDB video database.

**Q: What are "positioned specials"?**
A: Some shows have specials that belong between specific episodes (TVDB provides this positioning data). When enabled in Settings → Shows, these specials appear at their correct position in the watch order instead of being excluded.

---

### Browse Mode

**Q: Why don't I see all my shows?**
A: Check your show filter, duration filter, and premiere settings. EasyTV only shows what matches your criteria.

**Q: Can I manually pick any episode, not just the "next" one?**
A: EasyTV is designed for "next episode" tracking. For browsing all episodes, use Kodi's normal library interface.

**Q: Why does the same show appear at a different position after watching?**
A: If you're sorted by "Last Watched," shows move to the top when you watch them.

---

### Random Playlist

**Q: Why does playlist building take several seconds?**
A: EasyTV queries your library, calculates candidates, checks for partials, and builds the playlist. This is normal for larger libraries.

**Q: Can I skip to the next item in a playlist?**
A: Yes, use Kodi's normal skip controls or the playlist window.

**Q: Why do I see the same show multiple times?**
A: "Allow multiple episodes of same TV Show" is enabled. Disable it for variety.

**Q: What's the maximum playlist length?**
A: 50 items. For longer viewing sessions, use Playlist Continuation.

---

### Content Filtering

**Q: How do I only watch comedies?**
A: Create a smart playlist filtering Genre = Comedy, then use it as EasyTV's show filter.

**Q: Can I exclude specific shows?**
A: Yes. Create a smart playlist with exclusion rules, or use manual show selection and don't select those shows.

**Q: How does duration filtering work with multi-episode files?**
A: Duration is calculated per-show (median of sample episodes), not per-file. Multi-episode files may report combined duration.

---

### Random-Order Shows

**Q: What happens when all episodes are watched?**
A: For "Unwatched only" selection, the show has no candidates. For "Both," watched episodes can still be picked.

**Q: Can I have different random-order settings in clones?**
A: Yes! Each clone has its own random-order show list.

**Q: With multi-instance sync, can each device have its own random-order list?**
A: No. With sync on, the list is shared so every device agrees on the next episode. Clones keep their own lists.

---

### Movies

**Q: Can I use EasyTV for movies only?**
A: Yes. Set Playlist content to "Movies only" for movie-exclusive random playlists. Browse Mode is TV-only.

**Q: Why aren't my movies appearing in playlists?**
A: Check Movie selection setting, verify you have movies matching your filter, and ensure Playlist content includes movies.

---

### Technical

**Q: How much storage does EasyTV use?**
A: Minimal. The duration cache and settings file are typically under 1MB combined.

**Q: Does EasyTV run all the time?**
A: The background service runs continuously (like all Kodi services) but uses minimal resources when idle.

**Q: Can I backup my EasyTV settings?**
A: Yes. Copy the `addon_data/script.easytv/` folder from your Kodi userdata directory.

---

## Getting Help

### Resources

| Resource | Link |
|----------|------|
| **GitHub Issues** | [Report a bug](https://github.com/Rouzax/script.easytv/issues) |
| **Kodi Forum** | [EasyTV Thread](https://forum.kodi.tv/showthread.php?tid=383902) |
| **Documentation** | You're here! |

### When Asking for Help

Include:
1. EasyTV version (from addon info)
2. Kodi version (from System → System info)
3. What you're trying to do
4. What's happening instead
5. Relevant settings
6. Log excerpts (if applicable)

---

## Related Pages

- **[Installation](installation.md):** Initial setup
- **[Settings Reference](settings-reference.md):** All settings explained
- **[Smart Playlist Integration](smart-playlist-integration.md):** Filtering troubleshooting
- **[Multi-Instance Sync](multi-instance-sync.md):** Sync setup and recovery
