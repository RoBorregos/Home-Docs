import argparse
import json
import os
import posixpath
import re
import sys
import urllib.request
from pathlib import Path

REPO = "RoBorregos/home2"
DOCS = Path(__file__).resolve().parent.parent / "docs"
AREAS = DOCS / "Areas"

READMES = {
    "README.md": ("index.md", "home2"),
    "vision/README.md": ("Computer Vision/vision.md", "Vision"),
    "vision/packages/object_detector_2d/scripts/embedding_gallery/README.md": ("Computer Vision/embedding_gallery.md", "Embedding Gallery"),
    "hri/README.md": ("HRI/hri.md", "HRI"),
    "hri/microservices/stt/README.md": ("HRI/stt.md", "Speech to Text"),
    "hri/proto_interfaces/README.md": ("HRI/proto_interfaces.md", "Proto Interfaces"),
    "hri/packages/display/display/README.md": ("HRI/display.md", "Display"),
    "manipulation/README.md": ("Manipulation/manipulation.md", "Manipulation"),
    "manipulation/packages/pick_and_place/README.md": ("Manipulation/pick_and_place.md", "Pick and Place"),
    "manipulation/packages/vamp_moveit_plugin/ReadMe.md": ("Manipulation/vamp_moveit_plugin.md", "VAMP MoveIt Plugin"),
    "navigation/README.md": ("Navigation/navigation.md", "Navigation"),
    "navigation/packages/map_context/config/rosbag/README.md": ("Navigation/rosbag.md", "Rosbags"),
    "simulation/frida_gz_sim/README.md": ("Simulation/simulation.md", "Simulation"),
    "robot_description/frida_description/README.md": ("Simulation/frida_description.md", "FRIDA Description"),
}

IGNORE_FILE = Path(__file__).resolve().parent / "home2_readmes.ignore"
IGNORE = {l.strip() for l in IGNORE_FILE.read_text().splitlines() if l.strip() and not l.startswith("#")}

LINK = re.compile(r"(!?)\[([^\]]*)\]\(([^)\s]+)((?:\s+\"[^\"]*\")?)\)")
FENCE = re.compile(r"^\s*(```|~~~)")


def fetch(url, accept=None):
    headers = {"User-Agent": "home-docs-sync"}
    if accept:
        headers["Accept"] = accept
    token = os.environ.get("GITHUB_TOKEN")
    if token and "api.github.com" in url:
        headers["Authorization"] = f"Bearer {token}"
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers)) as resp:
        return resp.read().decode("utf-8")


def resolve_sha(ref):
    return fetch(f"https://api.github.com/repos/{REPO}/commits/{ref}", "application/vnd.github.sha").strip()


def last_change(src, sha):
    return json.loads(fetch(f"https://api.github.com/repos/{REPO}/commits?sha={sha}&path={src}&per_page=1"))[0]["sha"]


def rewrite_links(text, src, sha):
    base = posixpath.dirname(src)

    def repl(m):
        bang, label, target, title = m.groups()
        if re.match(r"^([a-z][a-z0-9+.-]*:|#)", target, re.I):
            return m.group(0)
        path, _, frag = target.partition("#")
        resolved = posixpath.normpath(path.lstrip("/") if path.startswith("/") else posixpath.join(base, path))
        if bang:
            return f"![{label}](https://raw.githubusercontent.com/{REPO}/{sha}/{resolved}{title})"
        url = f"https://github.com/{REPO}/blob/{sha}/{resolved}" + (f"#{frag}" if frag else "")
        return f"[{label}]({url}{title})"

    out, in_fence = [], False
    for line in text.splitlines():
        if FENCE.match(line):
            in_fence = not in_fence
        out.append(line if in_fence else LINK.sub(repl, line))
    return "\n".join(out)


def is_substantive(text):
    return any(line.strip() and not line.lstrip().startswith("#") for line in text.splitlines())


def render(src, title, text, sha):
    body = rewrite_links(text, src, sha).strip()
    lines = body.splitlines()
    if lines and lines[0].startswith("# "):
        heading, body = lines[0], "\n".join(lines[1:]).strip()
    else:
        heading = f"# {title}"
    source = f"https://github.com/{REPO}/blob/{sha}/{src}"
    return (
        f"---\ntitle: {json.dumps(title)}\n---\n\n{heading}\n\n"
        f'!!! info "Synced from home2"\n'
        f"    Generated from [`home2/{src}`]({source}) @ `{sha[:7]}` by `scripts/sync_home2_readmes.py`. "
        f"Edit the README in home2 instead of this page.\n\n{body}\n"
    )


def build(sha):
    files = {}
    for src, (target, title) in READMES.items():
        if src in IGNORE:
            continue
        text = fetch(f"https://raw.githubusercontent.com/{REPO}/{sha}/{src}")
        if not is_substantive(text):
            print(f"skip {src}: no content beyond headings", file=sys.stderr)
            continue
        files[AREAS / target] = render(src, title, text, last_change(src, sha))

    for folder in managed_dirs():
        pages = sorted(p.name for p in files if p.parent == folder)
        if pages:
            files[folder / ".pages"] = nav_file(folder, pages)
    return files


def nav_file(folder, pages):
    # In a folder with several pages, list the area's own README first as "Overview",
    # so the nav doesn't repeat the folder name (HRI > HRI).
    overview = {target for src, (target, _) in READMES.items() if src.count("/") == 1}
    main = [p for p in pages if (folder / p).relative_to(AREAS).as_posix() in overview]
    # Trailing "..." keeps hand-written subfolders (e.g. guides/) in the nav
    if len(pages) < 2 or not main:
        return "nav:\n" + "".join(f"    - {p}\n" for p in pages) + "    - ...\n"
    rest = [p for p in pages if p != main[0]]
    return f"nav:\n    - Overview: {main[0]}\n" + "".join(f"    - {p}\n" for p in rest) + "    - ...\n"


def managed_dirs():
    return {(AREAS / target).parent for src, (target, _) in READMES.items() if src not in IGNORE} - {AREAS}


def stale(files):
    return [p for d in managed_dirs() if d.is_dir() for p in d.glob("*.md") if p not in files]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--ref", default="main")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--report")
    args = parser.parse_args()

    sha = resolve_sha(args.ref)
    files = build(sha)
    changed = [p for p, c in files.items() if not p.exists() or p.read_text() != c]
    removed = stale(files)

    lines = [("remove " if p in removed else "update ") + str(p.relative_to(DOCS.parent)) for p in changed + removed]
    for line in lines:
        print(line)
    if args.report:
        Path(args.report).write_text(
            f"Sync of READMEs from [{REPO}@{sha[:7]}](https://github.com/{REPO}/commit/{sha}).\n\n"
            + "".join(f"- `{line}`\n" for line in lines)
        )
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as out:
            out.write(f"sha={sha[:7]}\n")
    if args.check:
        sys.exit(1 if changed or removed else 0)

    for p in changed:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(files[p])
    for p in removed:
        p.unlink()
    print(f"home2 @ {sha}")


if __name__ == "__main__":
    main()
