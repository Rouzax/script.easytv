# Example Setup: One Library, Several Channels

This page walks through a real setup: EasyTV plus four copies (clones), each added to the skin's home menu as its own entry. Opening an entry gives a list made for one viewing mood, such as "carry on with what I'm watching" or "start something new". Every value below is the actual configuration; copy it as a whole, or take the parts you like.

| Home menu entry | What it lists | How the list looks |
|-----------------|---------------|--------------------|
| **In Progress** | Shows you are part-way through | Episode list, most recently watched first |
| **Season Premiere** | Shows whose next episode starts a new season | Ten random shows, a different set each time |
| **Show Premiere** | Shows you haven't started yet | Ten random shows, a different set each time |
| **Ask me** | Shows ready to start (a first season or a new one), narrowed by two questions | Episode list, alphabetical |

The main EasyTV add-on does the background work for all of them: it tracks the next episode of every show and writes the [auto-created smart playlists](auto-generated-playlists.md).

---

## Before You Start

- EasyTV installed and its background service running (see [Installation](installation.md)).
- A Kodi smart playlist with the TV shows you want EasyTV to consider, saved in Kodi's video playlists folder. This example calls it `TV Shows.xsp`. Leave out shows you never want offered, such as children's shows on a living room device. Without such a playlist, skip the show filter steps and EasyTV uses your whole library.
- For the last section only: two or more Kodi devices with [multi-instance sync](multi-instance-sync.md) set up.

---

## Step 1: The Main Add-on

Open **Add-ons → EasyTV → Configure** and set:

| Setting | Value | Why |
|---------|-------|-----|
| **Shows → Show Filter → Use only selected shows** | On | Limits EasyTV to the shows in your playlist |
| **Shows → Show Filter → Selection method** | Use a smart playlist | The playlist decides, so a show added to it later is included without changing EasyTV |
| **Shows → Show Filter → Smart playlist** | Use default | Uses one playlist without asking each time |
| **Shows → Show Filter → Choose playlist file...** | `TV Shows.xsp` | |
| **Advanced → Background Service → Export Episode smart playlists** | On | Writes the `EasyTV - Episode - ...` playlists |
| **Advanced → Background Service → Export TVShow smart playlists** | On | Writes the `EasyTV - TVShow - ...` playlists for skin widgets |
| **Advanced → Background Service → Apply show filter to smart playlists** | On | Keeps those playlists to the shows in `TV Shows.xsp` |

Everything else keeps its default. You can still open the main add-on: by default it asks whether to show the episode list or start a random playlist. If you only use the copies, leave the main add-on out of your home menu; its background service runs either way.

---

## Step 2: Make the Copies

In the main add-on's settings, choose **Advanced → Tools → Create EasyTV copy...** and make four copies named:

- `EasyTV - In Progress`
- `EasyTV - Season Premiere`
- `EasyTV - Show Premiere`
- `EasyTV - Ask me`

The name is the add-on's name in Kodi; see [Creating a Clone](clones.md#creating-a-clone). Each copy appears under **Add-ons → Program add-ons**.

> **A new copy starts with EasyTV's default settings,** not with the main add-on's. Set the show filter again in every copy: in its settings, **Shows → Show Filter → Use only selected shows** On, **Selection method** Use a smart playlist, **Smart playlist** Use default, and **Choose playlist file...** `TV Shows.xsp`. The steps below assume you have done this.

In each copy, also set **EasyTV → On Launch → When I open EasyTV** to **Show episode list**, so the entry opens its list straight away.

---

## Step 3: Configure Each Copy

Open each copy's settings from **Add-ons → Program add-ons → (the copy) → Configure**. The tables list only the settings that differ from the defaults, apart from the show filter and launch setting from Step 2.

### In Progress: carry on with what you're watching

| Setting | Value |
|---------|-------|
| **Shows → Show Filter → Series premieres** | Skip |
| **Shows → Show Filter → Season premieres** | Skip |
| **Browse Mode → Appearance → View style** | Split View |
| **EasyTV → Appearance → Set custom icon** | Golden Hour |

**What it does:** shows whose next episode is the first of a series or of a season are left out, so the list holds the shows you are in the middle of. A premiere you stopped part-way through stays in the list, so you can finish it. The default sort, **Last Watched**, puts the show you watched most recently at the top.

### Season Premiere: a new season of a show you follow

| Setting | Value |
|---------|-------|
| **Shows → Show Filter → Series premieres** | Skip |
| **Shows → Show Filter → Season premieres** | Only |
| **Browse Mode → Appearance → View style** | Split View |
| **Browse Mode → Appearance → Return to EasyTV after playback** | Off |
| **Browse Mode → Sorting → Sort by** | Random |
| **Browse Mode → Performance → Limit shows displayed** | On (**Maximum shows** stays at 10) |
| **EasyTV → Appearance → Theme** | Ultraviolet |
| **EasyTV → Appearance → Set custom icon** | Ultraviolet |

**What it does:** only shows whose next episode is episode 1 of season 2 or later appear. **Random** with a limit of 10 gives a short list with a different selection each time you open it, instead of a long alphabetical one where the same shows always come first. With **Return to EasyTV after playback** off, Kodi doesn't come back to this list when the episode ends. Once you have started the season, the show is no longer a premiere, and it moves to **In Progress**.

### Show Premiere: something you haven't started

| Setting | Value |
|---------|-------|
| **Shows → Show Filter → Series premieres** | Only |
| **Shows → Show Filter → Season premieres** | Skip |
| **Browse Mode → Appearance → View style** | Split View |
| **Browse Mode → Sorting → Sort by** | Random |
| **Browse Mode → Performance → Limit shows displayed** | On (**Maximum shows** stays at 10) |
| **EasyTV → Appearance → Theme** | Nightfall |
| **EasyTV → Appearance → Set custom icon** | Nightfall |

**What it does:** only shows whose next episode is S01E01 appear: shows in your playlist you have never started. As with Season Premiere, you get ten random ones each time.

### Ask me: pick by mood

| Setting | Value |
|---------|-------|
| **EasyTV → Guided questions → Ask what I'm in the mood for on launch** | On |
| **EasyTV → Guided questions → Genres to avoid** | Skip |
| **EasyTV → Guided questions → Era** | Skip |
| **EasyTV → Guided questions → Rating** | Skip |
| **EasyTV → Guided questions → How much to watch** | Pre-set |
| **EasyTV → Guided questions → Pre-set how much to watch** | A few episodes available (3+) |
| **Shows → Show Filter → Series premieres** | Only |
| **Shows → Show Filter → Season premieres** | Only |
| **Browse Mode → Appearance → View style** | Split View |
| **Browse Mode → Appearance → Return to EasyTV after playback** | Off |
| **Browse Mode → Sorting → Sort by** | Show Name |

**What it does:** before the list opens, EasyTV asks two [guided questions](guided-questions.md), **Genres** and **Episode length**, which stay on their default **Ask**. The other questions are skipped, apart from **How much to watch**, which silently keeps only shows with at least three episodes ready, so you don't start something with a single episode available. With both premiere settings on **Only**, the list holds shows ready to start from a first episode: a new show, or a new season of one you follow. Your answers apply to this one opening and are not saved.

Don't confuse this copy with the **Ask me** choice of **When I open EasyTV**, which asks whether to show the episode list or start a random playlist. This copy is called "Ask me" because of the guided questions.

---

## Step 4: Add Them to the Home Menu

Add each copy to your skin's home menu as you would any program add-on. For a matching menu icon per entry, see [Menu Icons](menu-icons.md).

The themes and add-on icons in the tables above are only there to tell the entries apart at a glance; any theme works.

---

## The Same Copies on a Second Device

With [multi-instance sync](multi-instance-sync.md), you make the copies once and install them on your other devices:

1. On the first device, share each copy. When you create a copy with sync on, EasyTV asks whether to share it; answer **Yes**. For a copy you already have, open **Advanced → Tools → Shared settings...** in the main add-on, select the copy and choose **Turn on**.
2. On the second device, open **Shared settings...**. The copies are listed as **Not installed**. Select each one and choose **Install**. No Kodi restart is needed. See [Installing a Clone Another Device Shares](multi-instance-sync.md#installing-a-clone-another-device-shares).
3. Each copy keeps the `TV Shows.xsp` playlist if a playlist with that name is in the second device's video playlists folder. Otherwise, choose it in the copy's settings, as the message at the end of the install says.
4. Add the copies to the second device's home menu.

From then on, a change to a copy's settings on one device reaches the same copy on the other. The main add-on's own settings are shared only for the groups you choose; see [Choose What Else to Share](multi-instance-sync.md#choose-what-else-to-share).

---

## Related Pages

- **[Clones](clones.md):** Creating, updating and removing copies
- **[Browse Mode](browse-mode.md):** The episode list, its views, sorting and premiere settings
- **[Guided Questions](guided-questions.md):** All six questions and their modes
- **[Auto-Created Smart Playlists](auto-generated-playlists.md):** The playlists the main add-on writes
- **[Multi-Instance Sync](multi-instance-sync.md):** Sharing settings and copies between devices
