# SPDX-License-Identifier: Apache-2.0
"""The files a visitor and GitHub's community profile look for are there, and say the right things.

A code of conduct with a contact, a security policy that sends a vulnerability somewhere private, issue
forms that parse (a form that does not parse is silently dropped by GitHub, and the visitor gets a blank
issue), a pull request template, and a README that links them.
"""

from __future__ import annotations

import pathlib
import re

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[1]
FORMS = ROOT / ".github" / "ISSUE_TEMPLATE"
CONTACT = "security@graal.systems"
ADVISORIES = "https://github.com/graalsystems/tranibor-agents/security/advisories/new"


def test_the_code_of_conduct_is_there_and_names_a_contact() -> None:
    text = (ROOT / "CODE_OF_CONDUCT.md").read_text(encoding="utf-8")
    assert "Contributor Covenant" in text
    assert CONTACT in text


def test_the_security_policy_sends_a_vulnerability_somewhere_private() -> None:
    text = (ROOT / "SECURITY.md").read_text(encoding="utf-8")
    assert CONTACT in text
    assert ADVISORIES in text
    assert "public issue" in text


def test_the_issue_forms_parse_and_send_a_vulnerability_elsewhere() -> None:
    forms = sorted(FORMS.glob("*.yml"))
    names = {form.name for form in forms}
    assert {"bug.yml", "feature.yml", "question.yml", "config.yml"} <= names
    for form in forms:
        data = yaml.safe_load(form.read_text(encoding="utf-8"))
        assert isinstance(data, dict), form.name
        if form.name == "config.yml":
            urls = [link["url"] for link in data["contact_links"]]
            assert ADVISORIES in urls
            continue
        assert data["name"] and data["description"], form.name
        assert data["body"], form.name
        for field in data["body"]:
            assert field["type"] in {"markdown", "textarea", "input", "dropdown", "checkboxes"}, form.name


def test_the_pull_request_template_asks_for_the_sign_off_and_a_new_version() -> None:
    text = (ROOT / ".github" / "PULL_REQUEST_TEMPLATE.md").read_text(encoding="utf-8")
    assert "Signed-off-by" in text
    assert "metadata.version" in text


def test_the_readme_links_them() -> None:
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    for target in ("CODE_OF_CONDUCT.md", "SECURITY.md", "CONTRIBUTING.md", "/issues/new/choose"):
        assert target in text, target


def test_the_readme_badge_counts_the_plugins_there_are() -> None:
    plugins = sorted(path.parent.name for path in (ROOT / "plugins").glob("*/plugin.yaml"))
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    badge = re.search(r"badge/plugins-(\d+)-", text)
    assert badge, "the README has no plugin-count badge"
    assert int(badge.group(1)) == len(plugins), f"the badge says {badge.group(1)}, there are {len(plugins)}"
    assert f'alt="{len(plugins)} plugins"' in text
