"""Ads and sitelinks whose final URL fails a live page check, or redirects elsewhere.

A redirect still works for visitors, but the ad shows one address and lands on
another, and an old path can be dropped from the site later. Point it at the page
it lands on.
"""

from __future__ import annotations

from ads_agent.analysis.checks.base import CheckInputs
from ads_agent.analysis.findings import Finding, finding_id


def run(inputs: CheckInputs) -> list[Finding]:
    failing = {c.url: c for c in inputs.page_checks if not c.ok}
    findings = _redirects(inputs)
    if not failing:
        return findings
    for link in inputs.snapshot.sitelinks:
        for url in link.final_urls:
            if url in failing:
                findings.append(
                    Finding(
                        id=finding_id("final_url", "sitelink", link.asset_id, url),
                        check="final_urls",
                        severity="critical",
                        title=f"Sitelink '{link.link_text}' points at a broken page",
                        facts={
                            "asset_id": link.asset_id,
                            "link_text": link.link_text,
                            "campaign_id": link.campaign_id,
                            "url": url,
                            "problems": failing[url].problems,
                        },
                        allowed_actions=["update_sitelink_url"],
                    )
                )
    for ad in inputs.snapshot.ad_urls:
        for url in ad.final_urls:
            if url in failing:
                findings.append(
                    Finding(
                        id=finding_id("final_url", "ad", ad.ad_id, url),
                        check="final_urls",
                        severity="critical",
                        title=f"Ad {ad.ad_id} points at a broken page",
                        facts={
                            "ad_id": ad.ad_id,
                            "ad_group_id": ad.ad_group_id,
                            "url": url,
                            "problems": failing[url].problems,
                        },
                    )
                )
    return findings


def _redirects(inputs: CheckInputs) -> list[Finding]:
    moved = {c.url: c.redirected_to for c in inputs.page_checks if c.ok and c.redirected_to}
    findings = [
        Finding(
            id=finding_id("final_url_redirect", "sitelink", link.asset_id, url),
            check="final_urls",
            severity="warning",
            title=f"Sitelink '{link.link_text}' redirects to {moved[url]}",
            facts={
                "asset_id": link.asset_id,
                "link_text": link.link_text,
                "campaign_id": link.campaign_id,
                "url": url,
                "redirects_to": moved[url],
            },
            allowed_actions=["update_sitelink_url"],
        )
        for link in inputs.snapshot.sitelinks
        for url in link.final_urls
        if url in moved
    ]
    findings += [
        Finding(
            id=finding_id("final_url_redirect", "ad", ad.ad_id, url),
            check="final_urls",
            severity="warning",
            title=f"Ad {ad.ad_id} redirects to {moved[url]}",
            facts={
                "ad_id": ad.ad_id,
                "ad_group_id": ad.ad_group_id,
                "url": url,
                "redirects_to": moved[url],
            },
        )
        for ad in inputs.snapshot.ad_urls
        for url in ad.final_urls
        if url in moved
    ]
    return findings
