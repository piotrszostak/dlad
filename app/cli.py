"""Simple command for testing without the UI (T13).

    python -m app.cli download <url> [--format opus|m4a|mp3] [--preset ID]

Builds the full preview (app.preview, same as the UI) for an album, playlist or video link,
waits for all metadata sources, submits a job to its own JobManager (no web server) and
prints progress in Polish until the job ends. Unresolved issues keep their defaults and end
up in "Do sprawdzenia"; a duplicate of a library album stops the command.
Exit code 0 when the album is done, 1 otherwise, 2 for bad input.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import time

from app import db, i18n, jobs, links, pool, preview, settings
from app.i18n import N_, tr
from app.models import (
    Format,
    JobSpec,
    LayoutMode,
    Preview,
)

STATE_PL = {
    "queued": N_("w kolejce"),
    "downloading": N_("pobieranie"),
    "downloaded": N_("pobrany"),
    "processing": N_("przetwarzanie"),
    "tagged": N_("otagowany"),
    "tagging": N_("tagowanie"),
    "done": N_("gotowe"),
    "skipped": N_("pominięty"),
    "error": N_("błąd"),
    "cancelled": N_("anulowane"),
}
POLL_S = 0.5


class CliError(Exception):
    """Problem shown to the user as is (Polish)."""


async def _build_preview(url: str, options: dict) -> Preview:
    """Full preview (same path as the UI): wait until all metadata sources finish."""
    try:
        preview_id = await preview.create_preview(url)
    except links.LinkError as exc:
        raise CliError(exc.message_pl) from exc
    except preview.ChannelLink as exc:
        raise CliError(tr("To link do kanału. Albumy z kanału wybierz w interfejsie.")) from exc
    await preview.patch_preview(
        preview_id,
        {k: options[k] for k in ("format", "template", "target_root")},
    )
    p = await preview.wait_settled(preview_id, jobs.METADATA_WAIT_S)
    if p is None or not p.tracks:
        errors = [
            str(data["error"])
            for data in (p.sources.values() if p else [])
            if isinstance(data, dict) and data.get("error")
        ]
        raise CliError(errors[0] if errors else tr("Nie udało się pobrać danych z linku."))
    if any(i.kind == "duplicate" and i.resolved is None for i in p.issues):
        raise CliError(tr("Ten album jest już w bibliotece. Pobierz go ponownie przez interfejs."))
    return p


def _print_preview(p: Preview) -> None:
    if p.release is not None and p.layout is not LayoutMode.PLAYLIST:
        year = f" ({p.release.release_year})" if p.release.release_year else ""
        print(f"{p.release.album_artist} – {p.release.album}{year}", flush=True)
    elif p.playlist_name:
        print(tr("Playlista: {name}", name=p.playlist_name), flush=True)
    selected = [t for t in p.tracks if t.selected and t.video_id]
    print(tr("Utwory: {n} z {n2}", n=len(selected), n2=len(p.tracks)), flush=True)
    status = ", ".join(f"{src.value}: {st}" for src, st in p.source_status.items())
    print(
        tr("Źródła: {status}; dopasowanie: {status2}", status=status, status2=p.match.status),
        flush=True,
    )
    for issue in p.issues:
        if issue.resolved is None:
            print(tr("Do sprawdzenia: {message}", message=issue.message), flush=True)


def _print_changes(job: dict, seen: dict[str, str]) -> None:
    state = job["state"]
    if seen.get("") != state:
        seen[""] = state
        print(f"[{tr(STATE_PL.get(state, state))}] {job['artist']} – {job['title']}", flush=True)
    for track in job["tracks"]:
        if seen.get(track["key"]) == track["state"]:
            continue
        seen[track["key"]] = track["state"]
        line = f"  {track['title']}: {tr(STATE_PL.get(track['state'], track['state']))}"
        if track["error_message"]:
            line += f" ({track['error_message']})"
        print(line, flush=True)


async def _download(url: str, fmt: str | None, preset: str | None) -> int:
    db.init()
    i18n.startup(settings.get_settings()["language"])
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
        print(tr("Pobieram dane (YouTube Music, Deezer, MusicBrainz)…"), flush=True)
        p = await _build_preview(url, options)
        _print_preview(p)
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
                raise CliError(tr("Zadanie zniknęło z bazy."))
            _print_changes(job, seen)
            brake = manager.status()["brake"]
            if brake and not brake_shown:
                brake_shown = True
                minutes = max(1, round((brake["until"] - time.time()) / 60))
                print(
                    tr(
                        "Hamulec: {reason} Wznowienie za ok. {minutes} min.",
                        reason=brake["reason"],
                        minutes=minutes,
                    ),
                    flush=True,
                )
            if job["state"] in ("done", "error", "cancelled"):
                break
            await asyncio.sleep(POLL_S)
        if job["error"]:
            print(tr("Błąd: {message_pl}", message_pl=job["error"]["message_pl"]), file=sys.stderr)
        for reason in job["review_reasons"]:
            print(tr("Do sprawdzenia: {reason}", reason=reason))
        if job["folder"]:
            print(
                tr(
                    "Folder: {target_root}/{folder}",
                    target_root=job["target_root"],
                    folder=job["folder"],
                )
            )
        print(f"Log: {manager.log_path(job_id)}")
        return 0 if job["state"] == "done" else 1
    finally:
        await manager.stop()
        jobs.set_manager(None)
        await worker_pool.stop()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.cli", description=tr("dlad bez interfejsu")
    )
    sub = parser.add_subparsers(dest="command", required=True)
    dl = sub.add_parser("download", help=tr("pobierz album, playlistę albo film"))
    dl.add_argument("url")
    dl.add_argument("--format", choices=[f.value for f in Format])
    dl.add_argument("--preset", help=tr("identyfikator zestawu ustawień"))
    args = parser.parse_args(argv)
    try:
        return asyncio.run(_download(args.url, args.format, args.preset))
    except CliError as exc:
        print(tr("Błąd: {exc}", exc=exc), file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print(tr("Przerwano. Zadanie dokończy się przy następnym uruchomieniu aplikacji."))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
