# The `home` branch

pyatv v0.18.0 plus a few open upstream pull requests and one part of our own. The default branch stays equal to upstream.

## Upstream pull requests

| Upstream PR | What it fixes | Drop it when |
|---|---|---|
| [2947](https://github.com/postlund/pyatv/pull/2947) | Pairing fails with srptools 2.0 | A pyatv release includes this PR or another srptools 2 fix |
| [2953](https://github.com/postlund/pyatv/pull/2953) | tvOS 27.2 shows apps as idle while they play | A pyatv release includes this PR or another tvOS 27.2 now-playing fix |
| [2939](https://github.com/postlund/pyatv/pull/2939) | A refused command, such as a failed app launch, looks like success | A pyatv release includes this PR or raises on `_ec` replies itself |

## Our own part: seeing the screen

`pyatv/support/screen.py` takes a screenshot of an Apple TV, finds an item by its text, moves the focus to it and presses Select when a new screenshot shows the focus there. Otherwise it stops with a plain sentence. Nothing else in pyatv imports it.

    pip install 'pyatv[screen] @ git+https://github.com/itsjeremyjohnson/pyatv@home'
    uv tool install --python 3.14 pymobiledevice3==11.84.0

- `pair(name, get_pin)` pairs for screenshots and returns the identifier that `screenshot(identifier)` takes. This pairing is separate from pyatv's own. The device must show Settings > Remotes and Devices > Remote App and Devices.
- `select_item(remote, "Text", capture)` does the rest. Pass the remote control of the Companion protocol, `atv.remote_control.get(Protocol.Companion)`.
- pymobiledevice3 is GPL-3.0 and pyatv is MIT, so it runs as a separate program and is never imported or listed as a dependency.
- Text recognition uses Vision, so it needs macOS. On Linux pass another `read` function to `select_item`, for example one that runs Tesseract.
- Images stay in memory.

## Moving to a new release

Branch from its tag, cherry-pick the commits still needed, and run `pytest tests` with `.[screen]` installed. When a release includes all three pull requests, drop those commits. The branch stays for our own part, which touches `pyatv/support/screen.py`, `tests/support/test_screen.py`, `pyproject.toml` and this file.
