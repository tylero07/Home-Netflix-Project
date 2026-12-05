# Zidoo collection repair

## Verified example — X-Men: Days of Future Past (2014)

On the Z9X Pro, the movie matched but appeared outside **X-Men Collection**. On the NAS, its folder was `/volume1/Media/movies/X/X-Men Days Of Future Past (2014)`. Both NFOs identified the same movie (IMDb `tt1877832`, TMDb `127585`), but only `movie.nfo` contained the collection. The video-stem file, `X-Men Days Of Future Past (2014).nfo`, had no `<set>` element.

We used the already-grouped X2 entry as a formatting reference and copied the collection block from Days of Future Past's own `movie.nfo` into its video-stem NFO. The edit preserved the other metadata, both video versions, and the generic NFO. The original video-stem NFO was saved in a hidden `.collection-backup-*` directory inside the movie folder.

```xml
<set>
  <name>X-Men Collection</name>
</set>
```

The movie eventually appeared inside **X-Men Collection** after several rescans and unmounting and remounting the source in Zidoo. The exact refresh that caused Zidoo to update its catalog was not isolated.

## Repeat for another correctly matched movie

1. Compare the generic and video-stem NFOs for the affected movie. Confirm their provider IDs agree. Check the video-stem NFO of a movie already in the intended Zidoo collection for the expected format.
2. Back up the affected video-stem NFO outside the visible media files. Copy only the verified `<set>` block from the affected movie's own `movie.nfo` as a direct child of `<movie>`. If a conflicting block already exists, stop and review the intended collection.
3. Parse the updated XML and verify the movie IDs and collection name before publishing it. Keep the backup for rollback.
4. Refresh the movie in Zidoo if possible. If the entry stays outside the collection, rescan only its letter source. If it still sticks, unmount and remount that location **in Zidoo**, then rescan the letter. Check membership by opening the collection on Poster Wall.
5. To undo the edit, restore the backed-up video-stem NFO and refresh that source.

**Origins: Wolverine** is outside this repair. Its generic NFO specifies **The Wolverine Collection**, which is the intended grouping for this library.
