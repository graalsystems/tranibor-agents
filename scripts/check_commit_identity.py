# SPDX-License-Identifier: Apache-2.0
"""Every commit of a pull request names its people one way, and names no session.

The history of this repository was rewritten on 2026-11-24 so that each person appears under one
identity, and the commit messages carry no session link: a maintainer under three addresses, an
assistant under eight model names, a `Claude-Session:` URL in a public message and placeholder
identities left by a local test (`t <t@t>`) had made the provenance of a line harder to read, which
is what the DCO is for. Nothing kept it so: the next merge brought all of it back.

So the `dco` job runs this check on the commits a pull request adds. It refuses:

* a `Claude-Session:` trailer, or a line that is only a claude.ai session link;
* a known person under another address than theirs (`CANONICAL`): author, committer,
  `Signed-off-by` and `Co-authored-by` alike, a model-suffixed `Claude Opus 5.5` included;
* a placeholder identity (`t@t`, `example.com`, `.test`, `localhost`...).

It does not refuse anyone else: these agents are open source, and a contributor who signs the DCO under
their own name is welcome. GitHub's own committer on a web merge is allowed for the same reason.

    python3 scripts/check_commit_identity.py <base> <tip>   # the commits of base..tip
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys

#: A known person's single identity, by the name they commit under (case-insensitive).
CANONICAL: dict[str, str] = {
    "vincent devillers": "vincent.devillers@layer4.fr",
    "claude": "noreply@anthropic.com",
}
#: An assistant's name with a model after it is still the assistant.
_ASSISTANT = re.compile(r"^claude\b", re.IGNORECASE)
#: The committer GitHub puts on a merge made in its web interface.
_GITHUB = ("GitHub", "noreply@github.com")
_PLACEHOLDER = re.compile(
    r"^(t@t(\.t)?|[^@]*@(example\.(com|org|net)|[^@]*\.test|[^@]*\.invalid|localhost))$",
    re.IGNORECASE,
)
_TRAILER = re.compile(r"^\s*(co-authored-by|signed-off-by)\s*:\s*(.*?)\s*<([^>]*)>\s*$", re.IGNORECASE)
_SESSION = re.compile(r"^\s*(claude-session\s*:|<?https://claude\.ai/code/session_\S*>?\s*$)", re.IGNORECASE)


def identity_problem(role: str, name: str, email: str) -> str | None:
    """Why `name <email>` may not appear as `role`, or None when it may."""
    if (name, email) == _GITHUB and role == "committer":
        return None
    if _PLACEHOLDER.match(email):
        return f"{role} `{name} <{email}>` is a placeholder identity"
    key = "claude" if _ASSISTANT.match(name) else name.strip().lower()
    expected = CANONICAL.get(key)
    if expected is None:
        return None
    canonical_name = "Claude" if key == "claude" else name
    if email.lower() != expected or (key == "claude" and name != "Claude"):
        return f"{role} `{name} <{email}>` must be `{canonical_name} <{expected}>`"
    return None


def problems(author: tuple[str, str], committer: tuple[str, str], message: str) -> list[str]:
    """Everything wrong with one commit's identities and trailers."""
    found = [
        p for p in (identity_problem("author", *author), identity_problem("committer", *committer)) if p is not None
    ]
    for line in message.splitlines():
        if _SESSION.match(line):
            found.append(f"a session link in the message: `{line.strip()}`")
            continue
        trailer = _TRAILER.match(line)
        if trailer:
            problem = identity_problem(trailer.group(1), trailer.group(2), trailer.group(3))
            if problem is not None:
                found.append(problem)
    return found


GIT = shutil.which("git") or "git"


def _git(*args: str) -> str:
    return subprocess.run([GIT, *args], check=True, capture_output=True, text=True, encoding="utf-8").stdout


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(__doc__.splitlines()[-1].strip(), file=sys.stderr)
        return 2
    base, tip = argv
    failures = 0
    for sha in _git("rev-list", f"{base}..{tip}").split():
        fields = _git("show", "-s", "--format=%an%x00%ae%x00%cn%x00%ce%x00%s%x00%B", sha).split("\0", 5)
        an, ae, cn, ce, subject, body = fields
        for problem in problems((an, ae), (cn, ce), body):
            print(f"::error::{sha[:10]} {subject}: {problem}")
            failures += 1
    if failures:
        print(
            f"{failures} problem(s). Commit as yourself (`git config user.email`), co-author an assistant as "
            "`Co-Authored-By: Claude <noreply@anthropic.com>`, and leave session links out of messages "
            "(CONTRIBUTING.md). `git rebase -i` then `--amend` fixes a branch."
        )
        return 1
    print("every commit names its people one way, and no session")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
