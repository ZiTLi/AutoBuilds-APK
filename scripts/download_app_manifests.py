#!/usr/bin/env python3
"""Download active and counterpart channel manifests for every configured app/source."""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.channel import channel_for_entry, manifest_asset_name, release_matches_channel


def run(args):
    env = {
        **os.environ,
        "GH_TOKEN": os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN", ""),
    }
    result = subprocess.run(args, text=True, capture_output=True, env=env)
    if result.returncode:
        raise RuntimeError((result.stderr or result.stdout).strip())
    return result.stdout


def _find_asset_name(release, wanted):
    """Return the release's real asset name matching `wanted`, ignoring case.

    patch-config may spell a source with capitals (e.g. "Hoo") while the
    manual pipeline publishes under the lowercased name, so an exact match
    would miss the manifest that is actually there.
    """
    wanted = wanted.lower()
    for item in release.get("assets", []):
        name = str(item.get("name", ""))
        if name.lower() == wanted:
            return name
    return None


def find_manifest_release(releases, app, source, channel):
    asset = manifest_asset_name(app, source, channel)
    candidates = [
        release for release in releases
        if not release.get("draft")
        and not release.get("prerelease")
        and release_matches_channel(str(release.get("tag_name", "")), channel)
        and _find_asset_name(release, asset)
    ]
    candidates.sort(key=lambda item: item.get("published_at") or "", reverse=True)
    if not candidates:
        return None, asset
    return candidates[0], _find_asset_name(candidates[0], asset)


def download_manifest(repo, release, asset, destination, output_dir):
    with tempfile.TemporaryDirectory(prefix="channel-manifest-") as temp_dir:
        run([
            "gh", "release", "download", release["tag_name"],
            "--repo", repo, "--pattern", asset, "--dir", temp_dir, "--clobber",
        ])
        downloaded = Path(temp_dir) / asset
        if not downloaded.is_file():
            raise RuntimeError(f"Download did not produce {asset} from {release['tag_name']}")
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(downloaded.read_bytes())
    print(f"Downloaded {release['tag_name']} / {asset} -> {destination}")


def main():
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    if not repo:
        raise RuntimeError("GITHUB_REPOSITORY is missing")

    config = json.loads(Path("patch-config.json").read_text(encoding="utf-8"))
    pages = json.loads(run([
        "gh", "api", "--paginate", "--slurp",
        f"repos/{repo}/releases?per_page=100",
    ]))
    releases = (
        [release for page in pages for release in page]
        if pages and isinstance(pages[0], list)
        else pages
    )

    output_dir = Path("app-manifests")
    output_dir.mkdir(exist_ok=True)

    for item in config["patch_list"]:
        # Local filenames are always lowercase; update_obtainium.py reads them
        # back under the same lowercase names.
        app = str(item["app_name"]).strip().lower()
        source = str(item["source"]).strip().lower()
        active_channel = channel_for_entry(item)
        other_channel = "dev" if active_channel == "auto" else "auto"

        active_release, active_asset = find_manifest_release(
            releases, app, source, active_channel
        )
        other_release, other_asset = find_manifest_release(
            releases, app, source, other_channel
        )

        # A channel toggle may precede its first publication. Reuse the previous
        # channel manifest to keep the stable Obtainium import available.
        selected_channel = active_channel
        selected_release, selected_asset = active_release, active_asset
        if selected_release is None:
            selected_channel = other_channel
            selected_release, selected_asset = other_release, other_asset
        if selected_release is None:
            if not item.get("last_channel"):
                # Registered (manual-only) pair that has never been published:
                # there is nothing to sync for it yet. Drop any stale local
                # copy so update_obtainium.py skips it too.
                print(f"{app}/{source}: never published; skipping")
                (output_dir / f"{app}__{source}.json").unlink(missing_ok=True)
                (output_dir / f"{app}__{source}__{other_channel}.json").unlink(missing_ok=True)
                continue
            raise RuntimeError(
                f"No dedicated release manifest found for {app}/{source} in either channel"
            )

        active_destination = output_dir / f"{app}__{source}.json"
        download_manifest(
            repo, selected_release, selected_asset, active_destination, output_dir
        )
        print(
            f"{app}/{source}: configured={active_channel}, "
            f"manifest_source={selected_channel}"
        )

        # When both channels have been published, keep the other manifest beside
        # the active one so the generator can enforce one Package ID across them.
        counterpart_path = output_dir / f"{app}__{source}__{other_channel}.json"
        if other_release is not None and selected_channel != other_channel:
            download_manifest(repo, other_release, other_asset, counterpart_path, output_dir)
        else:
            counterpart_path.unlink(missing_ok=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(f"ERROR: {error}", file=sys.stderr)
        sys.exit(1)
