# Clones

> **Configured under** **Settings → Advanced → Tools → Create EasyTV copy...**

Create multiple EasyTV instances with completely independent settings. Each clone is a separate addon that shares the core code but maintains its own configuration.

---

## Why Clone?

| Use Case | Main EasyTV | Clone |
|----------|-------------|-------|
| **Different content** | All shows | Only comedies |
| **Different modes** | Browse mode | Random playlist |
| **Different users** | Adult content | Kids-only content |
| **Different rooms** | Living room setup | Bedroom setup |

---

## Creating a Clone

1. Go to **Settings → Advanced → Tools**
2. Click **Create EasyTV copy...** The settings screen closes while the copy is made, and opens again when it is done.
3. Enter a name for the clone (e.g., "Kids TV", "Comedies"). A name with an opening bracket that is never closed, such as "Kids (TV", is refused, because Kodi can't reliably start an add-on with such a name; "Kids (TV)" is fine.
4. A progress dialog shows the creation steps
5. With [multi-instance sync](multi-instance-sync.md) on, EasyTV asks whether to share the new clone with your other devices (see [Sharing a Clone's Settings](multi-instance-sync.md#sharing-a-clones-settings)). Without it, there is no question.
6. A message says the clone is ready to use. You don't need to restart Kodi. Its settings screen shows the names of its settings after the next Kodi start; until then some labels may be missing.

### What Gets Created

A new addon appears in **Add-ons → Program add-ons**:

- Named exactly as you typed it. The keyboard starts with "EasyTV - ", which you can keep or delete (e.g., "EasyTV - Kids TV" or "Kids TV")
- Completely separate settings
- Uses the same background service data
- Can be added to your home screen independently

---

## Clone Settings

Each clone has its own:

- Launch behavior (Browse vs Random vs Ask)
- [Guided questions](guided-questions.md) configuration, including remembered answers
- Show filter (which shows to include)
- Smart playlist selection
- Random-order shows list
- Browse mode appearance
- Random playlist configuration
- All playback settings

With [multi-instance sync](multi-instance-sync.md), the settings of a clone can be kept the same as those of the clone with the same name on your other devices. See [Sharing a Clone's Settings](multi-instance-sync.md#sharing-a-clones-settings).

The show filter and random-order shows list are each clone's own. They are configured in the clone's settings and do not inherit from the main addon or from other clones. A clone's show filter controls which shows the clone includes; its random-order shows list controls which of those shows use random episode selection. Both must be configured separately in the clone's own settings.

A clone keeps a random-order show's episode until you watch it, like the main addon. If the main addon also has the show in random order, the clone shows the same episode as the main addon. Otherwise the clone picks its own episode and saves it in `random_picks.json` in the clone's own add-on data folder, so the same episode is still waiting after you close the clone or restart Kodi.

**Performance note:** In Browse Mode, a clone with random-order shows performs a brief per-show metadata lookup on window open for each random-order show whose selected episode differs from the main addon's cached pick (approximately 85 ms per such show). Shows the main addon also has in random order need no lookup, because the clone uses the main addon's episode. Very large random-order lists make a clone's Browse Mode open slower. Random Playlist mode is not affected.

### Custom Icons for Clones

Each clone can have its own custom icon, making them visually distinct in Kodi menus:

1. Open the clone's settings
2. Go to **EasyTV > Appearance**
3. Click **Set custom icon**
4. Pick one of EasyTV's built-in icons, or choose an image file

This makes it easy to identify different clones at a glance (e.g., a kids icon for a kids-only clone).

This sets the add-on's own icon, shown in the add-on browser. For the icon next to the clone in your skin's home menu, see [Menu Icons](menu-icons.md).

---

## Clone Limitations

Clones share:

- The core EasyTV code
- The background service's show/episode data
- Duration cache
- Auto-created smart playlists (managed by main addon only)

Clones do NOT:

- Affect each other's settings or the main addon's settings
- Track episodes of their own. A clone uses the next episodes the main add-on's background service tracks, also with [multi-instance sync](multi-instance-sync.md). Its settings can be shared with your other devices, but its episode data is the main add-on's.
- Run their own background service. The main EasyTV addon handles all background work for every clone.

### Clone Random-Order Limitations

These are architectural, not tuning issues: a clone runs the addon code but has no background service of its own and cannot own the shared per-show display state (that belongs to the main addon's service). So a clone resolves its picks locally and, in Browse Mode, fetches their metadata on demand rather than from the shared cache.

**Browse Mode performance.** Opening Browse Mode triggers a brief per-show metadata lookup for each random-order show whose clone pick differs from the main addon's cached episode (approximately 85 ms per show). Shows that are also random-order in the main addon need no lookup. Very large random-order lists will slow the clone's Browse Mode open noticeably. Random Playlist mode is not affected.

**"Both" mode with "Allow multiple episodes" (lazy queue).** When a clone's Episode Selection is set to "Both" and "Allow multiple episodes of same TV show" is also enabled, playlist replenishment runs through a lazy queue managed by the background service. On this path the clone's random-order selection is not applied; random-order shows follow the service's shared episode tracking instead. All other mode combinations apply the clone's random-order selection correctly.

**Premiere filter with random-order shows.** When premiere filtering is active (Skip or Only premieres), the premiere check uses the main addon's cached episode for each random-order show rather than the clone's random pick. A show could be included or excluded based on the wrong episode. This is a non-default setting and affects only random-order shows that are also subject to premiere filtering.

**"Allow multiple episodes" with random-order shows (Unwatched mode).** When "Allow multiple episodes of same TV show" is enabled and Episode Selection is Unwatched, subsequent episode picks for a random-order show are anchored to the service's cached episode rather than the clone's actual first pick. Rarely, the same episode may appear more than once within a single playlist build.

---

## Updating Clones

When you update EasyTV (install a new version), EasyTV updates your clones by itself. About a minute after the new version starts, the background service updates every clone that is on another version, and a notification says how many it updated. You don't need to do anything.

It waits while anything is playing, and skips a clone that is open at that moment; both are tried again a couple of minutes later. A clone you disabled in Kodi is left alone. If an update fails, EasyTV doesn't try that clone again until Kodi restarts.

A clone that is still on the old version, because it was open, failed to update, or you opened it before the service got to it, asks when you open it:

1. A dialog says "A new version of EasyTV is available. The clone needs to be updated before it can be used. Update now?"
2. Click **Update**
3. A progress dialog shows the update steps, and a message says when it is done

With [multi-instance sync](multi-instance-sync.md) on, you can also update a clone from **Settings → Advanced → Tools → Shared settings...**: an outdated clone shows **Update first**; select it and choose **Update**. Close the clone first if it is open: EasyTV doesn't update a clone while it is running, and says so.

The update process:

- Preserves all clone settings, the clone's icon, and whether it is shared with your other devices
- Builds the new version next to the old one first, so a failed update leaves the old clone working
- Takes just a few seconds

---

## Installing a Clone From Another Device

With [multi-instance sync](multi-instance-sync.md), a clone you made on one device can be installed on your other devices from **Shared settings...**, without making it again by hand and without restarting Kodi. See [Installing a Clone Another Device Shares](multi-instance-sync.md#installing-a-clone-another-device-shares).

---

## Removing a Clone

1. Go to **Settings → Add-ons → My add-ons → Program add-ons**
2. Find the clone (e.g., "EasyTV - Kids TV")
3. Click **Uninstall**

This removes only the clone, and only on this device: the main EasyTV addon stays, and so does the clone on your other devices. If your other devices share the clone, **Shared settings...** lists it again as **Not installed**, so you can install it back later.

---

## Example: Clones as Home Menu Channels

A common setup uses the main add-on for the background work and one clone per viewing mood as home menu entries: one for the shows you are in the middle of, one for new seasons, one for shows you haven't started, and one that asks what you are in the mood for. [Example Setup](example-setups.md) walks through such a setup with every setting it uses.

---

## Related Pages

- **[Settings Reference](settings-reference.md):** All EasyTV settings
- **[Multi-Instance Sync](multi-instance-sync.md):** Sharing a clone's settings between your devices
- **[Example Setup](example-setups.md):** Four clones as home menu channels, step by step
- **[Auto-Created Smart Playlists](auto-generated-playlists.md):** Apply show filter to smart playlists
- **[Smart Playlist Integration](smart-playlist-integration.md):** Filter strategies that pair with clones
- **[Menu Icons](menu-icons.md):** Matching home-menu icons for each clone
