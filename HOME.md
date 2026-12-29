# The `home` branch

pyatv v0.18.0 plus a few open upstream pull requests. The default branch stays equal to upstream.

| Upstream PR | What it fixes | Drop it when |
|---|---|---|
| [2947](https://github.com/postlund/pyatv/pull/2947) | Pairing fails with srptools 2.0 | A pyatv release includes this PR or another srptools 2 fix |
| [2953](https://github.com/postlund/pyatv/pull/2953) | tvOS 27.2 shows apps as idle while they play | A pyatv release includes this PR or another tvOS 27.2 now-playing fix |
| [2939](https://github.com/postlund/pyatv/pull/2939) | A refused command, such as a failed app launch, looks like success | A pyatv release includes this PR or raises on `_ec` replies itself |

To move to a new release, branch from its tag, cherry-pick the commits still needed, and run `pytest tests`.
When a release includes all three, use the release and retire this branch.
