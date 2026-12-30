# SPDX-License-Identifier: Apache-2.0
"""Every commit of a pull request is certified by a person (the DCO, `CONTRIBUTING.md`).

A person's commit carries `Signed-off-by`. A commit that Tranibor's own agents wrote carries none: the
Developer Certificate of Origin is a statement about the right to submit a change, and a program cannot
make it. The person who approves the agents' pull request certifies it, so this check lets such a commit
through, on two conditions that hold together:

* the pull request was opened by the platform's GitHub App (`PLATFORM_APP`). GitHub sets that login, and
  nobody else can open a pull request under it;
* the commit's author and committer are both the platform's address (`PLATFORM_EMAIL`): what a person
  adds to the agents' pull request is theirs to sign.

The address alone proves nothing: anyone can write it in a commit of their own.

    python3 check_sign_off.py <base> <tip> [<login of the pull request's author>]
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys

#: The login GitHub gives the App the platform opens its pull requests with.
PLATFORM_APP = "tranibor-app[bot]"
#: The address the platform's runner commits under (`commit_email` of the core's `publishing.json`).
PLATFORM_EMAIL = "tranibor-bot@graal.systems"
_SIGNED = re.compile(r"^Signed-off-by: .+ <.+@.+>", re.IGNORECASE | re.MULTILINE)

GIT = shutil.which("git") or "git"


def certified(author_email: str, committer_email: str, message: str, opened_by: str) -> bool:
    """Whether a person certifies this commit: signed off, or the platform's in its own pull request."""
    if _SIGNED.search(message):
        return True
    return opened_by == PLATFORM_APP and author_email == committer_email == PLATFORM_EMAIL


def _git(*args: str) -> str:
    return subprocess.run([GIT, *args], check=True, capture_output=True, text=True, encoding="utf-8").stdout


def main(argv: list[str]) -> int:
    if len(argv) not in (2, 3):
        print((__doc__ or "").splitlines()[-1].strip(), file=sys.stderr)
        return 2
    base, tip = argv[:2]
    opened_by = argv[2] if len(argv) == 3 else ""
    missing = 0
    for sha in _git("rev-list", f"{base}..{tip}").split():
        author, committer, subject, message = _git("show", "-s", "--format=%ae%x00%ce%x00%s%x00%B", sha).split("\0", 3)
        if not certified(author, committer, message, opened_by):
            print(f"::error::commit without Signed-off-by: {sha[:10]} {subject}")
            missing += 1
    if missing:
        print(
            f"{missing} unsigned commit(s). `git commit --amend -s` on the last one, or "
            f"`git rebase --signoff {base}` for the whole branch. See DCO and CONTRIBUTING.md."
        )
        return 1
    print("every commit carries its Signed-off-by, or is the platform's in a pull request a person approves")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
