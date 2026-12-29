"""Unit tests for pyatv.support.screen.

All screens are drawn here. The names on them are made up.
"""

import asyncio
import os
from pathlib import Path
import stat
import sys
import time

import pytest

pytest.importorskip("PIL")

from PIL import Image, ImageDraw, ImageFont  # noqa: E402

from pyatv.support import screen  # noqa: E402
from pyatv.support.screen import Box, ScreenError  # noqa: E402

pytestmark = pytest.mark.asyncio

PROFILES = ["Maple", "Otter", "Juniper", "Kids", "Add Profile"]
COLORS = ["#b03040", "#3060b0", "#308050", "#a07020", "#444444"]


class FakeScreen:
    """An Apple TV that draws its items and moves focus with the remote."""

    def __init__(self, items, focus=0, columns=None, buttons=False, wrap=False):
        self.items, self.focus, self.buttons = items, focus, buttons
        self.columns, self.wrap = columns or len(items), wrap
        self.title = "Open in another app?" if buttons else "Choose a Profile"
        self.selected = None
        self.pressed = []
        self.stuck = False
        self.banner = False
        self.noise = 0
        self.asleep = False

    def _press(self, key):
        self.pressed.append(key)
        column, row = self.focus % self.columns, self.focus // self.columns
        step = {"left": -1, "right": 1, "up": -self.columns, "down": self.columns}[key]
        edge = {
            "left": column == 0,
            "right": column == self.columns - 1 or self.focus == len(self.items) - 1,
            "up": row == 0,
            "down": self.focus + self.columns >= len(self.items),
        }[key]
        if self.stuck:
            return
        if not edge:
            self.focus += step
        elif self.wrap:
            self.focus = (self.focus + step) % len(self.items)

    async def left(self):
        self._press("left")

    async def right(self):
        self._press("right")

    async def up(self):
        self._press("up")

    async def down(self):
        self._press("down")

    async def select(self):
        self.pressed.append("select")
        self.selected = self.items[self.focus]

    def _tile(self, index):
        if self.buttons:
            return 660, 420 + index * 110, 600, 80
        row, column = divmod(index, self.columns)
        left = 960 - (self.columns * 300 - 80) // 2 + column * 300
        return left, 250 + row * 370, 220, 220

    def layout(self):
        """Return the texts and where they are, as a perfect text reader would."""
        lines = [(self.title, 960, 130, 64)]
        for index, item in enumerate(self.items):
            left, top, width, height = self._tile(index)
            offset = height / 2 if self.buttons else height + 45
            lines.append((item, left + width / 2, top + offset, 32))
        return lines

    async def capture(self):
        if self.asleep:
            return Image.new("RGB", screen.SIZE)
        image = Image.new("RGB", screen.SIZE, "#141414")
        draw = ImageDraw.Draw(image)
        for index in range(len(self.items)):
            left, top, width, height = self._tile(index)
            focused = index == self.focus and self.selected is None
            grow = 8 if focused else 0
            area = (left - grow, top - grow, left + width + grow, top + height + grow)
            fill = COLORS[index % len(COLORS)]
            if self.buttons:
                fill = "white" if focused else "#333333"
            draw.rounded_rectangle(
                area, 16, fill, outline="white" if focused else None, width=6
            )
        for index, (text, x, y, size) in enumerate(self.layout()):
            focused = index - 1 == self.focus and self.selected is None
            color = "white" if focused or index == 0 else "#999999"
            if self.buttons and focused:
                color = "black"
            font = ImageFont.load_default(size)
            draw.text((x, y), text, color, font, anchor="mm")
        if self.banner:
            draw.rounded_rectangle((1400, 40, 1860, 140), 30, "#dddddd")
        if self.noise:
            self.noise -= 1
            draw.rectangle((100, 800, 1800, 1000), fill="#ffffff")
        return image

    def read(self, image):
        if not image.getbbox():
            return []
        return [
            (
                text,
                Box(x / 1920 - 0.04, y / 1080 - 0.02, x / 1920 + 0.04, y / 1080 + 0.02),
            )
            for text, x, y, _ in self.layout()
        ]

    async def choose(self, item, read=None):
        return await screen.select_item(
            self, item, self.capture, read or self.read, settle=0
        )


@pytest.mark.parametrize("start", range(len(PROFILES)))
@pytest.mark.parametrize("item", PROFILES)
async def test_selects_item_from_any_start(start, item):
    tv = FakeScreen(PROFILES, focus=start)
    assert await tv.choose(item) == f"I selected “{item}” and the screen changed."
    assert tv.selected == item


@pytest.mark.parametrize("start", [0, 1, 2])
@pytest.mark.parametrize("item", ["Open", "Not Now", "Cancel"])
async def test_selects_stacked_button(start, item):
    tv = FakeScreen(["Open", "Not Now", "Cancel"], start, columns=1, buttons=True)
    await tv.choose(item)
    assert tv.selected == item


@pytest.mark.parametrize("start", range(6))
@pytest.mark.parametrize("item", ["One", "Four", "Six"])
async def test_selects_in_two_rows(start, item):
    items = ["One", "Two", "Three", "Four", "Five", "Six"]
    tv = FakeScreen(items, start, columns=3)
    await tv.choose(item)
    assert tv.selected == item


async def test_ignores_screenshot_banner():
    tv = FakeScreen(PROFILES, focus=0)
    left = tv.left

    async def left_and_banner():
        await left()
        tv.banner = True

    tv.left = left_and_banner
    await tv.choose("Juniper")
    assert tv.selected == "Juniper"


async def test_looks_again_after_animation():
    tv = FakeScreen(PROFILES, focus=2)
    left = tv.left

    async def left_and_noise():
        await left()
        tv.noise = 1

    tv.left = left_and_noise
    await tv.choose("Maple")
    assert tv.selected == "Maple"


@pytest.mark.parametrize(
    "change,item,message",
    [
        ({}, "Badger", "can't see “Badger”"),
        ({"items": ["Maple", "Maple"]}, "Maple", "more than once"),
        ({"stuck": True}, "Otter", "couldn't move the highlight"),
        ({"asleep": True}, "Otter", "can't read anything"),
    ],
)
async def test_never_selects_when_unsure(change, item, message):
    tv = FakeScreen(PROFILES)
    for name, value in change.items():
        setattr(tv, name, value)
    with pytest.raises(ScreenError, match=message):
        await tv.choose(item)
    assert tv.selected is None


@pytest.mark.parametrize("items", [PROFILES, PROFILES[:2]])
async def test_does_not_select_wrong_item_when_focus_wraps(items):
    tv = FakeScreen(items, focus=0, wrap=True)
    with pytest.raises(ScreenError, match="can't tell which item"):
        await tv.choose("Maple")
    assert tv.selected is None


async def test_stops_when_whole_screen_changes():
    tv = FakeScreen(PROFILES, focus=2)
    tv.left = lambda: _set(tv, "noise", 99)
    with pytest.raises(ScreenError, match="can't tell which item"):
        await tv.choose("Maple")
    assert tv.selected is None


async def _set(tv, name, value):
    setattr(tv, name, value)


async def test_reads_again_when_reading_stalls(monkeypatch):
    monkeypatch.setattr(screen, "READ_TIMEOUT", 0.1)
    tv = FakeScreen(PROFILES, focus=2)
    stalls = [0.5]

    def _read(image):
        if stalls:
            time.sleep(stalls.pop())
        return tv.read(image)

    await tv.choose("Maple", _read)
    assert tv.selected == "Maple"


async def test_reports_select_without_effect():
    tv = FakeScreen(PROFILES, focus=1)
    tv.select = lambda: asyncio.sleep(0)
    assert "looks the same" in await tv.choose("Maple")


@pytest.mark.skipif(sys.platform != "darwin", reason="needs macOS")
@pytest.mark.parametrize("item", ["Juniper", "add profile"])
async def test_reads_screen_with_vision(item):
    pytest.importorskip("Vision")
    tv = FakeScreen(PROFILES, focus=0)
    await tv.choose(item, screen.read_text)
    assert tv.selected.casefold() == item.casefold()


@pytest.fixture(name="program")
def program_fixture(tmp_path):
    """Return a function that installs a stand-in for pymobiledevice3."""

    def _install(code):
        path = tmp_path / "program"
        path.write_text(f"#!{sys.executable}\nimport sys, pathlib, time\n{code}")
        path.chmod(0o700)
        return str(path)

    return _install


@pytest.mark.skipif(sys.platform == "win32", reason="needs /dev/fd")
async def test_screenshot(program, tmp_path):
    Image.new("RGB", (3840, 2160), "#ff8000").save(tmp_path / "drawn.png")
    script = program(
        "assert sys.argv[sys.argv.index('--udid') + 1] == 'some-id'\n"
        f"data = pathlib.Path({str(tmp_path / 'drawn.png')!r}).read_bytes()\n"
        "pathlib.Path(sys.argv[-1]).write_bytes(data)\n"
    )
    image = await screen.screenshot("some-id", script)
    assert image.size == screen.SIZE
    assert image.getpixel((5, 5)) == (255, 128, 0)


@pytest.mark.skipif(sys.platform == "win32", reason="needs /dev/fd")
@pytest.mark.parametrize("code", ["sys.exit(1)", "time.sleep(60)"])
async def test_screenshot_fails(program, code):
    with pytest.raises(ScreenError, match="couldn't take a screenshot"):
        await screen.screenshot("some-id", program(code), timeout=1)


async def test_program_missing(tmp_path):
    with pytest.raises(ScreenError, match="isn't installed"):
        await screen.screenshot("some-id", str(tmp_path / "missing"))


PAIR = """
name = sys.argv[sys.argv.index('--name') + 1]
pin = input("Enter PIN: ")
if (name, pin) == ("Some TV", "123456"):
    pathlib.Path({!r}, "remote_new-id.plist").write_text("key")
"""


@pytest.mark.skipif(sys.platform == "win32", reason="needs a script")
async def test_pair(program, tmp_path):
    (tmp_path / "remote_old-id.plist").write_text("key")

    async def get_pin():
        return "123456\n"

    script = program(PAIR.format(str(tmp_path)))
    assert await screen.pair("Some TV", get_pin, script, tmp_path) == "new-id"
    record = tmp_path / "remote_new-id.plist"
    assert stat.S_IMODE(os.stat(record).st_mode) == 0o600


@pytest.mark.skipif(sys.platform == "win32", reason="needs a script")
@pytest.mark.parametrize(
    "code,message", [(PAIR, "Pairing failed"), ("sys.exit(1)", "isn't ready to pair")]
)
async def test_pair_fails(program, tmp_path, code, message):
    async def get_pin():
        return "000000"

    script = program(code.format(str(tmp_path)))
    with pytest.raises(ScreenError, match=message):
        await screen.pair("Some TV", get_pin, script, Path(tmp_path))
