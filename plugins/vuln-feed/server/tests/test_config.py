# SPDX-License-Identifier: Apache-2.0
"""The configuration (config.py): the feed's URL is required and HTTPS; what is typed is checked at start-up."""

from __future__ import annotations

import ssl

import pytest
import trustme

from tranibor_vuln_feed.config import FAKE_FEED_URL, Settings

URL = "https://detector.example.com/feed/vulnerability"


def test_defaults() -> None:
    settings = Settings.from_env({"VULN_FEED_URL": URL})
    assert settings.feed_url == URL and settings.token is None and settings.ca_cert is None
    assert (settings.max_age_hours, settings.timeout_s) == (48, 20)
    assert settings.instance == "vuln-feed" and not settings.fake
    assert settings.verify() is True, "a public CA by default"


def test_typed_values() -> None:
    settings = Settings.from_env(
        {
            "VULN_FEED_URL": f" {URL} ",
            "VULN_FEED_TOKEN": " s3cret-value ",
            "VULN_FEED_MAX_AGE_HOURS": "26",
            "VULN_FEED_TIMEOUT_S": "25",
            "TRANIBOR_INSTANCE_NAME": "feed-prod",
        }
    )
    assert settings.feed_url == URL
    assert settings.token is not None and settings.token.get_secret_value() == "s3cret-value"
    assert "s3cret-value" not in repr(settings)
    assert (settings.max_age_hours, settings.timeout_s, settings.instance) == (26, 25, "feed-prod")


def test_the_fake_needs_no_configuration_and_honours_a_given_url() -> None:
    assert Settings.from_env({"VULN_FEED_FAKE": "1"}).feed_url == FAKE_FEED_URL
    assert Settings.from_env({"VULN_FEED_FAKE": "1", "VULN_FEED_URL": URL}).feed_url == URL


@pytest.mark.parametrize(
    ("env", "match"),
    [
        ({}, "VULN_FEED_URL"),
        ({"VULN_FEED_URL": "http://detector.example.com/feed"}, "https://"),
        ({"VULN_FEED_URL": URL, "VULN_FEED_TIMEOUT_S": "26"}, "TIMEOUT_S"),
        ({"VULN_FEED_URL": URL, "VULN_FEED_TIMEOUT_S": "0"}, "TIMEOUT_S"),
        ({"VULN_FEED_URL": URL, "VULN_FEED_MAX_AGE_HOURS": "two"}, "MAX_AGE_HOURS"),
        ({"VULN_FEED_URL": URL, "VULN_FEED_MAX_AGE_HOURS": "0"}, "MAX_AGE_HOURS"),
        ({"VULN_FEED_URL": URL, "VULN_FEED_CA_CERT": "not a certificate"}, "PEM"),
        (
            {"VULN_FEED_URL": URL, "VULN_FEED_CA_CERT": "-----BEGIN CERTIFICATE-----\nAAAA\n-----END CERTIFICATE-----"},
            "VULN_FEED_CA_CERT",
        ),
    ],
)
def test_a_wrong_value_refuses_to_start(env: dict[str, str], match: str) -> None:
    with pytest.raises(ValueError, match=match):
        Settings.from_env(env)


def test_a_private_ca_is_what_the_feed_s_certificate_is_checked_against() -> None:
    ca = trustme.CA()
    settings = Settings.from_env({"VULN_FEED_URL": URL, "VULN_FEED_CA_CERT": ca.cert_pem.bytes().decode()})
    context = settings.verify()
    assert isinstance(context, ssl.SSLContext)
    assert context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname
    subjects = [dict(field[0] for field in cert["subject"]) for cert in context.get_ca_certs()]
    assert any("trustme" in s.get("organizationName", "").lower() for s in subjects), subjects
