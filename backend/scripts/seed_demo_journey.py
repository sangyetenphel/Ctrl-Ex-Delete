"""
DEMO ONLY: fills ONE installation (one phone) with a few weeks of realistic
history through the public API, so the scrapbook (photobook) and the room's
bookshelf have something to show. It talks only to the API, never to the
database or S3 directly, so it works the same against local and Render.

What it adds, one day at a time (backdated, ending yesterday so today's
check-in is still free for a live demo):
  check-in -> picks the planned activity from that day's cards ->
  "I'll try this" -> uploads a photo -> "Add to my scrapbook" (reflection).
Each completed activity becomes one book on the shelf and one scrapbook page.

Run from the backend/ folder with the venv active (needs Pillow):

    pip install pillow                      # once; pillow-heif too for .HEIC files
    # 1. See the plan and which photo goes with each activity (changes nothing)
    python -m scripts.seed_demo_journey --installation-id <ID> --photos ~/Desktop/ced-photos --dry-run
    # 2. Seed it (asks you to confirm the server and the ID first)
    python -m scripts.seed_demo_journey --installation-id <ID> --photos ~/Desktop/ced-photos
    # Against Render instead of your local backend:
    python -m scripts.seed_demo_journey --api https://<your-render-app>.onrender.com --installation-id <ID> ...

Photos: put one per activity in the --photos folder, named after the
activity's slug (see --dry-run), e.g. green_space_walk.jpg. Or number them
01.jpg, 02.jpg ... in plan order. .jpg, .jpeg, .png, .heic and .webp all
work. Each photo is turned upright, resized to 1600 px and re-saved as a JPEG
without its metadata (so no GPS location is uploaded), like the app does.
An activity with no photo gets a plain placeholder card with --placeholders.

The installation must be new (no check-ins yet): the activity cards depend on
earlier history, and the plan is chosen so each day's planned activity is one
of that day's three cards on a fresh installation. To start over, reset the
installation first (scripts/reset_installation.py) and run this again.
"""
import argparse
import io
import shutil
import subprocess
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path
from uuid import UUID

import requests

# ─────────────────────────────────────────────
# The plan: oldest day first. days_ago counts back from today.
# The arc: heavy and missing them at first, hopeful by the end.
# ─────────────────────────────────────────────

PLAN = [
    dict(days_ago=21, feeling="heavy", contact_urge=8, energy_level="low",
         hardest_areas=["missing_relationship", "resisting_contact"],
         activity="short_stroll", thought_about_ex="a_lot", mood_change="a_little_better",
         note="I almost texted them this morning. Went for a short walk instead and by the "
              "time I got back the urge had passed. Small win."),
    dict(days_ago=20, feeling="heavy", contact_urge=6, energy_level="low",
         hardest_areas=["missing_relationship"],
         activity="old_hobby", thought_about_ex="a_lot", mood_change="about_the_same",
         note="Pulled my old guitar out from under the bed. My fingers forgot everything, "
              "but for five minutes I wasn't thinking about them."),
    dict(days_ago=18, feeling="missing_them", contact_urge=7, energy_level="medium",
         hardest_areas=["resisting_contact"],
         activity="walk_with_friend", thought_about_ex="a_lot", mood_change="a_little_better",
         note="Maya came over and we walked to get boba. I talked about them the whole "
              "time and she just listened. I needed that."),
    dict(days_ago=17, feeling="heavy", contact_urge=5, energy_level="low",
         hardest_areas=["wanting_answers"],
         activity="notice_nature_outside", thought_about_ex="a_little", mood_change="a_little_better",
         note="Sat on a bench outside the library and watched the clouds. I don't need "
              "every answer today."),
    dict(days_ago=15, feeling="getting_through", contact_urge=5, energy_level="medium",
         hardest_areas=["rebuilding_confidence"],
         activity="green_space_walk", thought_about_ex="a_little", mood_change="much_better",
         note="Walked through the park behind campus. The leaves are all orange now. "
              "I thought about them less on the way back."),
    dict(days_ago=14, feeling="getting_through", contact_urge=4, energy_level="low",
         hardest_areas=["feeling_lonely"],
         activity="text_a_friend", thought_about_ex="a_little", mood_change="a_little_better",
         note="Texted my cousin just to say hi. We ended up sending memes for an hour."),
    dict(days_ago=12, feeling="missing_them", contact_urge=6, energy_level="medium",
         hardest_areas=["missing_relationship"],
         activity="photo_walk", thought_about_ex="a_lot", mood_change="a_little_better",
         note="Went on a photo walk and made myself find three small details. A red leaf, "
              "a cat in a window, a sticker on a lamppost. Hard day, better evening."),
    dict(days_ago=11, feeling="getting_through", contact_urge=4, energy_level="medium",
         hardest_areas=["rebuilding_confidence"],
         activity="cook_new_recipe", thought_about_ex="a_little", mood_change="much_better",
         note="Made a pasta I'd never tried with what was in the fridge. It was actually "
              "good! I forgot I like cooking for myself."),
    dict(days_ago=9, feeling="hopeful", contact_urge=3, energy_level="medium",
         hardest_areas=["feeling_lonely"],
         activity="call_family", thought_about_ex="a_little", mood_change="much_better",
         note="Called my mom for almost an hour. She told me stories about her first "
              "breakup and we laughed so much."),
    dict(days_ago=8, feeling="getting_through", contact_urge=3, energy_level="high",
         hardest_areas=["resisting_contact"],
         activity="strength_workout", thought_about_ex="not_really", mood_change="much_better",
         note="Went to the campus gym and did my old routine. Didn't check my phone once."),
    dict(days_ago=6, feeling="hopeful", contact_urge=2, energy_level="medium",
         hardest_areas=["rebuilding_confidence"],
         activity="draw_or_paint", thought_about_ex="not_really", mood_change="a_little_better",
         note="Followed a beginner watercolor video. It's messy but I'm keeping it."),
    dict(days_ago=4, feeling="hopeful", contact_urge=2, energy_level="high",
         hardest_areas=["feeling_lonely"],
         activity="shared_meal", thought_about_ex="not_really", mood_change="much_better",
         note="Cooked dinner with my roommates. Everyone brought one thing and we ate way "
              "too much. I felt really at home."),
    dict(days_ago=3, feeling="hopeful", contact_urge=1, energy_level="medium",
         hardest_areas=["rebuilding_confidence"],
         activity="refresh_your_space", thought_about_ex="not_really", mood_change="much_better",
         note="Moved my desk by the window and put up new prints. The room feels like mine "
              "again."),
    dict(days_ago=1, feeling="hopeful", contact_urge=1, energy_level="high",
         hardest_areas=["rebuilding_confidence"],
         activity="intro_workshop", thought_about_ex="not_really", mood_change="much_better",
         note="Went to a beginner pottery workshop by myself. My bowl is lopsided and I "
              "love it. I'm starting to like who I am on my own."),
]

PHOTO_EXTENSIONS = (".jpg", ".jpeg", ".png", ".heic", ".heif", ".webp")
MAX_SIDE = 1600
MAX_BYTES = 5 * 1024 * 1024
CATEGORY_COLORS = {  # placeholder cards only
    "outdoor_movement": ((107, 168, 74), (198, 226, 170)),
    "mindfulness_rest": ((122, 134, 199), (205, 210, 240)),
    "solo_exploration": ((224, 150, 70), (248, 220, 180)),
    "social_connection": ((214, 104, 128), (246, 200, 210)),
}


class SeedError(Exception):
    pass


# ─────────────────────────────────────────────
# Photos
# ─────────────────────────────────────────────

def find_photo(folder: Path | None, number: int, slug: str) -> Path | None:
    """<slug>.<ext> first, then <NN>.<ext> or <NN>-anything.<ext> by plan order."""
    if folder is None:
        return None
    files = [p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in PHOTO_EXTENSIONS]
    for p in files:
        if p.stem.lower() == slug:
            return p
    prefix = f"{number:02d}"
    for p in sorted(files):
        stem = p.stem.lower()
        if stem == prefix or stem.startswith(prefix + "-") or stem.startswith(prefix + "_"):
            return p
    return None


def _pil():
    try:
        from PIL import Image, ImageOps  # noqa: F401
    except ImportError:
        raise SeedError("Photos need Pillow: run  pip install pillow  in the backend venv.") from None
    return Image, ImageOps


def _open_image(path: Path):
    Image, _ = _pil()
    if path.suffix.lower() in (".heic", ".heif"):
        try:
            import pillow_heif
            pillow_heif.register_heif_opener()
        except ImportError:
            # macOS can convert HEIC itself.
            if shutil.which("sips"):
                tmp = Path(tempfile.mkdtemp()) / (path.stem + ".jpg")
                subprocess.run(["sips", "-s", "format", "jpeg", str(path), "--out", str(tmp)],
                               check=True, capture_output=True)
                path = tmp
            else:
                raise SeedError(f"{path.name}: HEIC needs  pip install pillow-heif  (or convert it to JPEG).") from None
    return Image.open(path)


def photo_jpeg(path: Path) -> bytes:
    """Upright, at most MAX_SIDE px, re-encoded as JPEG with no metadata (no EXIF/GPS)."""
    Image, ImageOps = _pil()
    with _open_image(path) as img:
        img = ImageOps.exif_transpose(img).convert("RGB")
        img.thumbnail((MAX_SIDE, MAX_SIDE))
        clean = Image.new("RGB", img.size)
        clean.paste(img)
        for quality in (85, 75, 65):
            buf = io.BytesIO()
            clean.save(buf, "JPEG", quality=quality, optimize=True)
            if buf.tell() <= MAX_BYTES:
                return buf.getvalue()
    raise SeedError(f"{path.name} is still over 5 MB after compressing.")


def placeholder_jpeg(title: str, category: str, day: date) -> bytes:
    """A plain card (category colors, the activity's title and date) for an activity with no photo."""
    Image, _ = _pil()
    from PIL import ImageDraw, ImageFont

    w, h = 1200, 1500
    top, bottom = CATEGORY_COLORS.get(category, ((150, 150, 150), (230, 230, 230)))
    img = Image.new("RGB", (w, h))
    draw = ImageDraw.Draw(img)
    for y in range(h):
        t = y / h
        draw.line([(0, y), (w, y)], fill=tuple(int(a + (b - a) * t) for a, b in zip(top, bottom)))

    def font(size):
        for name in ("Helvetica.ttc", "Arial.ttf", "DejaVuSans.ttf", "LiberationSans-Regular.ttf"):
            try:
                return ImageFont.truetype(name, size)
            except OSError:
                continue
        return ImageFont.load_default(size)

    big, small = font(64), font(40)
    words, lines, line = title.split(), [], ""
    for word in words:
        test = f"{line} {word}".strip()
        if draw.textlength(test, font=big) > w - 160:
            lines.append(line)
            line = word
        else:
            line = test
    lines.append(line)
    y = h // 2 - len(lines) * 45
    for text in lines:
        draw.text(((w - draw.textlength(text, font=big)) / 2, y), text, font=big, fill="white")
        y += 90
    stamp = day.strftime("%B %-d") if sys.platform != "win32" else day.strftime("%B %d")
    draw.text(((w - draw.textlength(stamp, font=small)) / 2, y + 40), stamp, font=small, fill="white")
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=85)
    return buf.getvalue()


# ─────────────────────────────────────────────
# API
# ─────────────────────────────────────────────

class Api:
    def __init__(self, base: str, installation_id: UUID):
        self.base = base.rstrip("/")
        self.session = requests.Session()
        self.session.headers["X-Installation-ID"] = str(installation_id)

    def call(self, method: str, path: str, **kwargs):
        # Render's free tier can take up to a minute to wake up.
        response = self.session.request(method, self.base + path, timeout=90, **kwargs)
        if response.status_code >= 400:
            raise SeedError(f"{method} {path} -> {response.status_code}: {response.text[:300]}")
        return response.json() if response.content else None


def check_fresh(api: Api) -> None:
    summary = api.call("GET", "/progress/summary")
    if summary["check_ins"] or summary["activities_selected"] or summary["memories"]:
        raise SeedError(
            f"This installation already has {summary['check_ins']} check-in(s), "
            f"{summary['activities_completed']} completed activit(ies) and {summary['memories']} memor(ies). "
            "The plan only lines up on a new installation: reset it first "
            "(python -m scripts.reset_installation <id>), then run this again."
        )
    if api.call("GET", "/activity-selections/current")["selection"]:
        raise SeedError("An activity is in progress on this installation; reset it first.")


def seed_day(api: Api, number: int, entry: dict, day: date, photos: Path | None,
             placeholders: bool, take_first: bool) -> str:
    answers = {k: entry[k] for k in ("feeling", "contact_urge", "energy_level", "hardest_areas")}
    api.call("POST", "/check-ins", json={**answers, "local_date": day.isoformat()})

    cards = api.call("GET", "/recommendations/latest")["recommendations"]
    pick = next((c for c in cards if c["activity"]["slug"] == entry["activity"]), None)
    if pick is None:
        shown = ", ".join(c["activity"]["slug"] for c in cards)
        if not take_first or not cards:
            raise SeedError(
                f"Day {number}: '{entry['activity']}' wasn't one of the cards ({shown}). "
                "The installation probably wasn't new. The check-in for this day was saved; "
                "reset the installation and run again, or rerun with --take-first."
            )
        pick = cards[0]
        print(f"   note: '{entry['activity']}' not offered, took '{pick['activity']['slug']}'")
    activity = pick["activity"]

    photo_path = find_photo(photos, number, activity["slug"])
    if photo_path is not None:
        jpeg = photo_jpeg(photo_path)
    elif placeholders:
        jpeg = placeholder_jpeg(activity["title"], activity["category"], day)
    else:
        raise SeedError(f"Day {number}: no photo for '{activity['slug']}' (use --placeholders to allow cards).")

    selection = api.call("POST", f"/recommendations/{pick['id']}/selection")
    upload = api.call("POST", "/scrapbook/photos")
    put = requests.put(upload["upload_url"], data=jpeg, headers={"Content-Type": "image/jpeg"}, timeout=60)
    if put.status_code >= 300:
        raise SeedError(f"Photo upload to S3 failed: {put.status_code} {put.text[:200]}")
    api.call("POST", f"/scrapbook/photos/{upload['id']}/complete")
    api.call("POST", "/reflections", json={
        "activity_selection_id": selection["id"],
        "thought_about_ex": entry["thought_about_ex"],
        "mood_change": entry["mood_change"],
        "note": entry["note"],
        "photo_id": upload["id"],
        "local_date": day.isoformat(),
    })
    return f"{activity['title']}  [{photo_path.name if photo_path else 'placeholder'}]"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--api", default="http://localhost:8000", help="backend URL (default: local)")
    parser.add_argument("--installation-id", required=True, type=UUID, help="the phone's installation ID")
    parser.add_argument("--photos", type=Path, help="folder of photos (slug.jpg or 01.jpg, 02.jpg ...)")
    parser.add_argument("--placeholders", action="store_true", help="use a plain card when a photo is missing")
    parser.add_argument("--dry-run", action="store_true", help="print the plan and photo matches; send nothing")
    parser.add_argument("--take-first", action="store_true",
                        help="if a planned activity isn't offered, take the first card instead of stopping")
    parser.add_argument("--yes", action="store_true", help="don't ask for confirmation")
    args = parser.parse_args()

    photos = args.photos.expanduser() if args.photos else None
    if photos is not None and not photos.is_dir():
        print(f"No such folder: {photos}")
        return 1

    today = date.today()
    print(f"Plan: {len(PLAN)} completed activities, {today - timedelta(PLAN[0]['days_ago'])} "
          f"to {today - timedelta(PLAN[-1]['days_ago'])}")
    missing = 0
    for n, entry in enumerate(PLAN, 1):
        found = find_photo(photos, n, entry["activity"])
        missing += found is None
        label = found.name if found else ("placeholder card" if args.placeholders else "MISSING PHOTO")
        print(f" {n:2d}. {today - timedelta(entry['days_ago'])}  {entry['activity']:<22} {label}")
    if args.dry_run:
        return 0
    if missing and not args.placeholders:
        print(f"\n{missing} photo(s) missing. Add them, or pass --placeholders.")
        return 1

    print(f"\nServer:          {args.api}\nInstallation ID: {args.installation_id}")
    if not args.yes and input("Seed this installation? Type yes: ").strip().lower() != "yes":
        print("Nothing sent.")
        return 0

    api = Api(args.api, args.installation_id)
    try:
        check_fresh(api)
        for n, entry in enumerate(PLAN, 1):
            day = today - timedelta(entry["days_ago"])
            print(f" {n:2d}. {day}  {seed_day(api, n, entry, day, photos, args.placeholders, args.take_first)}")
    except (SeedError, requests.RequestException) as error:
        print(f"\nStopped: {error}")
        return 1

    shelf = api.call("GET", "/progress/bookshelf")
    print(f"\nDone. Bookshelf: {shelf['total_completed']} books. "
          "Pull to refresh or reopen the app to see the scrapbook and shelf.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
