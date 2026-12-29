"""See the screen of an Apple TV and select an item on it by its text.

This part is optional. Install pyatv[screen] for image handling and, on macOS, text
recognition. Screenshots come from pymobiledevice3, which must be installed separately
as a program. It has another license (GPL) and is never imported here.

Images are kept in memory. They are never written to disk or to the log.
"""

import asyncio
from asyncio.subprocess import DEVNULL, PIPE, Process
from dataclasses import dataclass
from io import BytesIO
import os
from pathlib import Path
import re
import sys
from typing import Awaitable, Callable, Dict, List, Optional, Sequence, Tuple

from PIL import Image, ImageChops, ImageStat

from pyatv.interface import RemoteControl

PROGRAM = "pymobiledevice3"
RECORDS = Path.home() / ".pymobiledevice3"

SIZE = (1920, 1080)
GRID = (240, 135)
# Difference (0-255) that makes a grid cell count as changed
CHANGED = 16
# tvOS shows a "Screenshot Taken" banner in this corner (left edge, bottom edge)
BANNER = (0.62, 0.16)
# A caption has its center at most this far below the item it belongs to
CAPTION = 0.08
# Time for the focus animation to finish
SETTLE = 1.0
# Reading takes 0.1 seconds, or a few seconds the first time
READ_TIMEOUT = 20.0


class ScreenError(Exception):
    """Raised with a plain sentence when the screen can't be used safely."""


@dataclass(frozen=True)
class Box:
    """Area on the screen, where the whole screen is 0.0-1.0 in both directions."""

    left: float
    top: float
    right: float
    bottom: float

    @property
    def center(self) -> Tuple[float, float]:
        """Return center of the box."""
        return (self.left + self.right) / 2, (self.top + self.bottom) / 2

    def contains(self, point: Tuple[float, float]) -> bool:
        """Return if a point is inside the box."""
        return (
            self.left <= point[0] <= self.right and self.top <= point[1] <= self.bottom
        )


Text = Tuple[str, Box]
Capture = Callable[[], Awaitable[Image.Image]]
Reader = Callable[[Image.Image], Sequence[Text]]


async def pair(
    name: str,
    get_pin: Callable[[], Awaitable[str]],
    program: str = PROGRAM,
    records: Path = RECORDS,
) -> str:
    """Pair for screenshots and return the identifier to pass to screenshot.

    The device must show Settings > Remotes and Devices > Remote App and Devices.
    It displays a PIN once pairing has started, which is when get_pin is called.
    """

    def _records() -> Dict[Path, int]:
        return {
            path: path.stat().st_mtime_ns for path in records.glob("remote_*.plist")
        }

    before = _records()
    process = await _start(
        program,
        *("remote", "pair", "--name", name),
        stdin=PIPE,
        stdout=PIPE,
        umask=0o077,  # the record holds a private key
    )
    try:
        assert process.stdin and process.stdout
        try:
            await asyncio.wait_for(process.stdout.readuntil(b"PIN:"), 30)
        except (asyncio.IncompleteReadError, asyncio.TimeoutError) as ex:
            raise ScreenError(
                "The TV isn't ready to pair. Open Settings, Remotes and Devices, "
                "Remote App and Devices on it."
            ) from ex
        process.stdin.write((await get_pin()).strip().encode() + b"\n")
        try:
            await asyncio.wait_for(process.communicate(), 30)
        except asyncio.TimeoutError:
            pass  # the record tells if it worked
    finally:
        await _stop(process)
    changed = [path for path, time in _records().items() if before.get(path) != time]
    if len(changed) != 1:
        raise ScreenError("Pairing failed. The PIN may be wrong or too old.")
    return changed[0].stem[len("remote_") :]


async def screenshot(
    identifier: str, program: str = PROGRAM, timeout: float = 30.0
) -> Image.Image:
    """Take a screenshot of a device paired with pair."""
    reader, writer = os.pipe()
    with open(reader, "rb") as stream:
        try:
            process = await _start(
                program,
                *("developer", "dvt", "screenshot", "--remotepairing"),
                *("--udid", identifier, f"/dev/fd/{writer}"),
                stdin=DEVNULL,
                stdout=DEVNULL,
                pass_fds=(writer,),
            )
        finally:
            os.close(writer)
        read = asyncio.ensure_future(asyncio.to_thread(stream.read))
        try:
            await asyncio.wait({read}, timeout=timeout)
        finally:
            await _stop(process)  # also ends the read
            data = await read
    try:
        return Image.open(BytesIO(data)).convert("RGB").resize(SIZE)
    except OSError as ex:
        raise ScreenError(
            "I couldn't take a screenshot. The TV may be asleep, out of reach "
            "or not paired for screenshots."
        ) from ex


async def _start(program: str, *args: str, **kwargs) -> Process:
    try:
        return await asyncio.create_subprocess_exec(
            program, *args, stderr=DEVNULL, **kwargs
        )
    except FileNotFoundError as ex:
        raise ScreenError(f"{program} isn't installed on this computer.") from ex


async def _stop(process: Process) -> None:
    if process.returncode is None:
        try:
            process.kill()
        except ProcessLookupError:
            pass
        await process.wait()


def read_text(image: Image.Image) -> List[Text]:
    """Return lines of text in an image, using the Vision framework in macOS."""
    if sys.platform != "darwin":
        raise ScreenError("Reading the screen needs macOS.")

    # pylint: disable-next=import-error,import-outside-toplevel
    import Vision

    # pylint: disable=no-member

    data = BytesIO()
    image.save(data, "BMP")
    request = Vision.VNRecognizeTextRequest.alloc().init()
    request.setUsesLanguageCorrection_(False)  # names are not in a dictionary
    handler = Vision.VNImageRequestHandler.alloc().initWithData_options_(
        data.getvalue(), None
    )
    success, _ = handler.performRequests_error_([request], None)
    if not success:
        raise ScreenError("I couldn't read the text on the screen.")
    lines = []
    for line in request.results():
        (left, bottom), (width, height) = line.boundingBox()  # origin is bottom left
        box = Box(left, 1 - bottom - height, left + width, 1 - bottom)
        lines.append((str(line.topCandidates_(1)[0].string()), box))
    return lines


def find_text(texts: Sequence[Text], wanted: str) -> Box:
    """Return where a text is. It must be a whole line and only be there once."""

    def _key(text: str) -> str:
        return re.sub(r"[\W_]+", " ", text).strip().casefold()

    if not texts:
        raise ScreenError(
            "I can't read anything on the screen. The TV may be asleep "
            "or playing a protected video."
        )
    found = [box for text, box in texts if _key(text) == _key(wanted)]
    if not found:
        raise ScreenError(f"I can't see “{wanted}” on the screen.")
    if len(found) > 1:
        raise ScreenError(f"“{wanted}” is on the screen more than once.")
    return found[0]


def _changes(before: Image.Image, after: Image.Image) -> Image.Image:
    """Return a grid with non-zero cells where two images differ."""
    grid = (
        ImageChops.difference(before, after)
        .convert("L")
        .resize(GRID, Image.Resampling.BOX)
        .point(lambda value: 255 if value > CHANGED else 0)
    )
    grid.paste(0, (int(BANNER[0] * GRID[0]), 0, GRID[0], int(BANNER[1] * GRID[1])))
    return grid


def moved_focus(
    before: Image.Image, after: Image.Image, key: str
) -> Optional[Tuple[Box, Box]]:
    """Return which item lost and which item got focus after a press.

    Returns None if nothing changed. A focus that moves changes exactly two items: the
    one that got brighter must also be the one in the direction of the press.
    """
    # pylint: disable=too-many-locals
    grid = _changes(before, after)
    if not grid.getbbox():
        return None

    sideways = key in ("left", "right")
    for gap in (1, 2, 4, 6):  # an item can change in parts, e.g. picture and caption
        parts = _split(grid, sideways, gap)
        if len(parts) != 2:
            continue
        sizes = [
            part.right - part.left if sideways else part.bottom - part.top
            for part in parts
        ]
        if max(sizes) > 2 * min(sizes) or max(sizes) > 0.5:
            continue
        old, new = parts if key in ("right", "down") else reversed(parts)
        if _gain(before, after, new) > 0 > _gain(before, after, old):
            return old, new
    raise ScreenError("I can't tell which item is highlighted, so I stopped.")


def _split(grid: Image.Image, sideways: bool, gap: int) -> List[Box]:
    """Split changed cells into parts with gap or more unchanged cells between."""
    width, height = grid.size
    length = width if sideways else height

    def _area(start: int, end: int) -> Tuple[int, int, int, int]:
        return (start, 0, end, height) if sideways else (0, start, width, end)

    lines = [i for i in range(length) if grid.crop(_area(i, i + 1)).getbbox()]
    parts: List[Box] = []
    start = lines[0]
    for line, following in zip(lines, lines[1:] + [length + gap]):
        if following - line > gap:
            area = _area(start, line + 1)
            left, top, right, bottom = grid.crop(area).getbbox() or (0, 0, 0, 0)
            parts.append(
                Box(
                    (area[0] + left) / width,
                    (area[1] + top) / height,
                    (area[0] + right) / width,
                    (area[1] + bottom) / height,
                )
            )
            start = following
    return parts


def _gain(before: Image.Image, after: Image.Image, box: Box) -> float:
    """Return how much brighter an area became."""
    width, height = before.size
    area = (
        round(box.left * width),
        round(box.top * height),
        round(box.right * width),
        round(box.bottom * height),
    )
    return (
        ImageStat.Stat(after.crop(area).convert("L")).mean[0]
        - ImageStat.Stat(before.crop(area).convert("L")).mean[0]
    )


def _next_key(focus: Box, target: Box, texts: Sequence[Text]) -> str:
    """Return the press that brings focus closer to target, or select if it is there."""
    left, top = target.center
    bottom = focus.bottom
    if not any(focus.contains(box.center) for _, box in texts):
        bottom += CAPTION  # no text of its own, so the text below is its caption
    if top < focus.top:
        return "up"
    if top > bottom:
        return "down"
    if left < focus.left:
        return "left"
    if left > focus.right:
        return "right"
    return "select"


async def select_item(
    remote: RemoteControl,
    item: str,
    capture: Capture,
    read: Reader = read_text,
    max_presses: int = 15,
    settle: float = SETTLE,
) -> str:
    """Move focus to the item with a text, select it and return what happened.

    Focus is found by moving it and looking at what changed. Select is only pressed
    when the latest image shows focus on the item. Raises ScreenError otherwise.
    """

    # pylint: disable=too-many-locals

    async def _press(key: str) -> None:
        await getattr(remote, key)()
        await asyncio.sleep(settle)

    async def _read(image: Image.Image) -> Sequence[Text]:
        # A Vision request sometimes never answers, while the next one does
        for _ in range(3):
            try:
                return await asyncio.wait_for(
                    asyncio.to_thread(read, image), READ_TIMEOUT
                )
            except asyncio.TimeoutError:
                pass
        raise ScreenError("Reading the screen took too long. Try again.")

    before = await capture()
    texts = await _read(before)
    target = find_text(texts, item)
    focus: Optional[Box] = None
    probes = ["left", "right", "down", "up"]

    for _ in range(max_presses):
        if focus:
            key = _next_key(focus, target, texts)
        elif probes:
            key = probes.pop(0)
        else:
            break
        if key == "select":
            await _press(key)
            return await _outcome(before, item, capture)

        await _press(key)
        after = await capture()
        try:
            move = moved_focus(before, after, key)
        except ScreenError:  # caught in the middle of an animation, look once more
            after = await capture()
            move = moved_focus(before, after, key)
        if move is None and focus:
            raise ScreenError(f"The highlight stopped before it reached “{item}”.")
        if move:
            old, new = move
            if focus and not focus.contains(old.center):
                raise ScreenError("The highlight jumped, so I stopped.")
            focus = new
        before = after
        texts = await _read(after)
        target = find_text(texts, item)
    raise ScreenError(f"I couldn't move the highlight to “{item}”.")


async def _outcome(before: Image.Image, item: str, capture: Capture) -> str:
    try:
        after = await capture()
    except ScreenError:
        return f"I selected “{item}”, but couldn't look at the screen afterwards."
    if _changes(before, after).getbbox():
        return f"I selected “{item}” and the screen changed."
    return f"I pressed Select on “{item}”, but the screen looks the same."
