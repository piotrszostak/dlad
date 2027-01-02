# Changelog

## 0.1.3 (2027-01-02)

- **Refresh metadata** changes nothing when the files cannot be renamed, for example on a full disk. Before, the names went back to the old ones, but the new tags stayed in the files.
- **Refresh metadata** works when two tracks have to swap their names.
- An album is no longer split between two disks when a USB stick is pulled out while **Change folder** is moving it. dlad copies everything first and deletes the old files last; after you plug the stick back in, the same move works again.
- A song no longer breaks when the stick is pulled out or dlad is stopped while a cover or tags are being written. The file is replaced only when the new one is complete.
- When the disk disappears, **Change folder**, **Refresh metadata** and the cover change say that the folder is disconnected, instead of a technical error.
- A download interrupted by pulling the stick out says so too, instead of "Unknown error".
- **Scan folders** removes hidden unfinished copies (`.dlad-….dlad-part`) older than a day.

## 0.1.2 (2027-01-01)

- **Check completeness** and **Refresh metadata** work for an album whose files do not tell how many tracks it has, or that lacks a whole disc. When editions of different sizes fit, dlad asks which one you have and remembers the answer.
- **Change edition** on the album page lists the MusicBrainz editions that fit your files and shows what is missing from the one you pick. Before, an edition once remembered could not be changed.
- Official audio is no longer taken for a video now and then. About one YouTube Music answer in 100 to 200 describes some tracks as videos of an "… - Topic" channel; the preview then showed up to 10 needless questions.
- Official audio with another number in the title is no longer offered for a video ("Variatio 19" for "Variatio 1", "Part 2" for "Part 1").
- An album link no longer fails now and then with "YouTube Music did not respond correctly." About one answer in 75 to 200 comes back empty; dlad now asks once more by itself.
- On a disk that ignores letter case (exFAT, FAT32: most USB sticks) a change of letter case alone works in **Refresh metadata** and **Change folder**. Before, both ended with "files already exist", and **Refresh metadata** had already changed the tags by then.
- A folder typed in another letter case on such a disk no longer shows up in the **Library** as a second album. Albums doubled this way disappear after **Scan folders**.
- When the disk with the music folder is disconnected, a download stops at once and says so, instead of "Unknown error" after everything has been downloaded.
- Changing a cover or moving an album on a full disk says that there is not enough space.
- Albums no longer disappear from the **Library** when a scan runs while the disk with the music folder is not connected and an empty folder is left in its place.
- Container mode with Docker: starting without the USB stick no longer leaves an empty folder owned by root where the stick should be. The container waits until you plug the stick in and run `dlad up`.
- An album folder that links to another disk no longer stops **Scan folders**.
- **Change edition**, **Check completeness** and **Refresh metadata** work for files whose tags carry a broken MusicBrainz release ID.
- Moving an album to a full disk no longer leaves an empty folder there.
- Checked with a real USB stick in exFAT, FAT32 and NTFS: download, **Browse**, moving albums, unplugging and a full disk; also with the library on a stick in container mode.

## 0.1.1 (2026-12-31)

- `dlad install` no longer asks for an e-mail address for MusicBrainz; it is now an optional field in **Settings** → **Downloads**. An address given earlier keeps working.
- The browser tab has an icon: the "d" of the dlad name.
- Covers in the **Library** show how many tracks are on disk, so one track from an album no longer looks like the whole album.
- One track picked from an album can be saved as a single: **Save as** in the preview, next to the format.
- **Check completeness** and **Refresh metadata** work for an album with missing tracks. Before, only a release with exactly as many tracks as there are files counted, so an incomplete album was never found.
- **Get the missing ones** opens the whole album also when only one song was saved from its own link, and selects tracks whose YouTube Music title has a "feat." credit.
- Tracks added to an album that is already on disk get the same album loudness (ReplayGain) as the earlier files. Before, the earlier files kept their old value and played louder or quieter than the rest. An album completed with an older version keeps its values until something is downloaded to it again.
- `dlad up` opens the browser only when the page answers. With Docker it did so about a second too early, so the browser could show an error.

## 0.1.0 (2026-12-29)

First release.

### What works

- Preview and download of albums, playlists, single tracks, videos and artist channels from YouTube Music and YouTube, in Opus, M4A or MP3 V0.
- Official audio instead of music videos, with the picked version shown in the preview.
- Basic tags, square cover and optional ReplayGain, with metadata from YouTube Music, Deezer and MusicBrainz.
- File names from a template, covers from four sources, your own cover from a file or an address.
- Splitting an album video by chapters and cutting non-music segments with SponsorBlock.
- Library with a player, folder scan, completeness check, metadata refresh and folder changes.
- Choice of the music folder in the browser (native mode).
- English and Polish, light and dark theme, phone-sized screens.
- Native installation (systemd user service) and container installation (Docker or Podman), optional PO tokens.

### Not checked yet

- Rootless Docker.
- **Browse** in the folder window with a real USB stick (checked in 0.1.2).
- Autostart after a real logout (it was checked by restarting the user session manager).
- Safari, screen readers, and distributions other than Arch Linux.
