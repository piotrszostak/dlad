"""Simple command for testing without the UI (T13).

    python -m app.cli download <url> [--format opus|m4a|mp3] [--preset ID]

Builds a minimal preview from YouTube Music (album links only for now), submits a job to
its own JobManager (no web server) and prints progress in Polish until the job ends.
Exit code 0 when the album is done, 1 otherwise, 2 for bad input.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import time
import uuid

from app import covers, db, jobs, links, pool, preview, settings
from app.metadata import ytmusic
from app.models import (
    Format,
    JobSpec,
    LayoutMode,
    LinkKind,
    MatchResult,
    PathResult,
    Preview,
    Source,
    from_dict,
    to_dict,
)

STATE_PL = {
    "queued": "w kolejce",
    "downloading": "pobieranie",
    "downloaded": "pobrany",
    "processing": "przetwarzanie",
    "tagged": "otagowany",
    "tagging": "tagowanie",
    "done": "gotowe",
    "skipped": "pominięty",
    "error": "błąd",
    "cancelled": "anulowane",
}
POLL_S = 0.5


class CliError(Exception):
    """Problem shown to the user as is (Polish)."""


async def _build_preview(url: str, options: dict) -> Preview:
    """Minimal preview from T10 data. T17 switches this to preview.create_preview."""
    try:
        link = links.classify(url)
    except links.LinkError as exc:
        raise CliError(exc.message_pl) from exc
    if link.kind is not LinkKind.YTM_ALBUM:
        raise CliError(
            "Z wiersza poleceń można na razie pobrać tylko album z YouTube Music. "
            "Pojedyncze filmy, playlisty i kanały pobierz przez interfejs."
        )
    try:
        release = await ytmusic.album(link)
    except ytmusic.YTMusicError as exc:
        raise CliError(exc.message_pl) from exc
    candidates = []
    chosen = None
    if release.cover_url:
        try:
            cover = await covers.register_remote(release.cover_url, Source.YTMUSIC)
            candidates.append(cover)
            chosen = cover.id
        except Exception as exc:  # the album still downloads, just without a cover
            print(f"Uwaga: nie udało się pobrać okładki ({exc}).", file=sys.stderr)
    result = await pool.get_pool().helper(
        "naming.build_paths",
        {
            "layout": LayoutMode.ALBUM.value,
            "release": to_dict(release),
            "tracks": [to_dict(t) for t in release.tracks],
            "template": options["template"],
            "ext": options["format"],
            "playlist_name": None,
            "folder_override": None,
            "existing": [],
            "collision_policy": options["collision_policy"],
        },
    )
    planned = {}
    if "error" not in result:
        planned = {k: from_dict(PathResult, v) for k, v in result["paths"].items()}
    p = Preview(
        id=uuid.uuid4().hex,
        url=link.url,
        kind=link.kind,
        layout=LayoutMode.ALBUM,
        release=release,
        playlist_name=None,
        tracks=list(release.tracks),
        match=MatchResult("confident", Source.YTMUSIC, [], ["Dane tylko z YouTube Music (CLI)."]),
        sources={Source.YTMUSIC: {"album": release.album, "album_artist": release.album_artist}},
        source_status={Source.YTMUSIC: "ok"},
        covers=candidates,
        chosen_cover=chosen,
        issues=[],
        auto_ready=True,
        paths=planned,
        folder_override=None,
        full_info_path=None,
        full_info_fetched_at=None,
        created_at=time.time(),
    )
    preview.store_preview(p)
    return p


def _print_changes(job: dict, seen: dict[str, str]) -> None:
    state = job["state"]
    if seen.get("") != state:
        seen[""] = state
        print(f"[{STATE_PL.get(state, state)}] {job['artist']} – {job['title']}", flush=True)
    for track in job["tracks"]:
        if seen.get(track["key"]) == track["state"]:
            continue
        seen[track["key"]] = track["state"]
        line = f"  {track['title']}: {STATE_PL.get(track['state'], track['state'])}"
        if track["error_message"]:
            line += f" ({track['error_message']})"
        print(line, flush=True)


async def _download(url: str, fmt: str | None, preset: str | None) -> int:
    db.init()
    worker_pool = pool.get_pool()
    await worker_pool.start()
    manager = jobs.JobManager(resume=False)
    jobs.set_manager(manager)
    try:
        await manager.start()
        overrides = {"format": fmt} if fmt else {}
        try:
            options = settings.resolve_job_options(preset, overrides)
        except ValueError as exc:
            raise CliError(str(exc)) from exc
        print("Pobieram dane albumu…", flush=True)
        p = await _build_preview(url, options)
        spec = JobSpec(
            preview_id=p.id,
            preset_id=options["preset_id"],
            format=Format(options["format"]),
            target_root=options["target_root"],
            template=options["template"],
            collision_policy=options["collision_policy"],
            sponsorblock=options["sponsorblock"],
            replaygain=bool(options["replaygain"]),
            ydl_extra=options["ydl_extra"],
            selected_keys=[t.key for t in p.tracks if t.selected and t.video_id],
        )
        try:
            job_id = await manager.submit(spec)
        except jobs.JobError as exc:
            raise CliError(exc.message_pl) from exc
        await manager.start_queue()  # also when autostart is off in the settings
        seen: dict[str, str] = {}
        brake_shown = False
        while True:
            job = manager.get_job(job_id)
            if job is None:
                raise CliError("Zadanie zniknęło z bazy.")
            _print_changes(job, seen)
            brake = manager.status()["brake"]
            if brake and not brake_shown:
                brake_shown = True
                minutes = max(1, round((brake["until"] - time.time()) / 60))
                print(f"Hamulec: {brake['reason']} Wznowienie za ok. {minutes} min.", flush=True)
            if job["state"] in ("done", "error", "cancelled"):
                break
            await asyncio.sleep(POLL_S)
        if job["error"]:
            print(f"Błąd: {job['error']['message_pl']}", file=sys.stderr)
        for reason in job["review_reasons"]:
            print(f"Do sprawdzenia: {reason}")
        if job["folder"]:
            print(f"Folder: {job['target_root']}/{job['folder']}")
        print(f"Log: {manager.log_path(job_id)}")
        return 0 if job["state"] == "done" else 1
    finally:
        await manager.stop()
        jobs.set_manager(None)
        await worker_pool.stop()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.cli", description="dlad bez interfejsu")
    sub = parser.add_subparsers(dest="command", required=True)
    dl = sub.add_parser("download", help="pobierz album z YouTube Music")
    dl.add_argument("url")
    dl.add_argument("--format", choices=[f.value for f in Format])
    dl.add_argument("--preset", help="identyfikator zestawu ustawień")
    args = parser.parse_args(argv)
    try:
        return asyncio.run(_download(args.url, args.format, args.preset))
    except CliError as exc:
        print(f"Błąd: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("Przerwano. Zadanie dokończy się przy następnym uruchomieniu aplikacji.")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
