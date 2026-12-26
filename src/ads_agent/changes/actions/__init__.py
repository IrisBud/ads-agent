"""Registry of change types. Adding a type = one module here + one line below.

Left out on purpose (the owner does these by hand): removing anything, changing the way
Google bids or taking off a click price limit, applying Google's recommendations, billing,
users and linking.
"""

from __future__ import annotations

from ads_agent.changes.actions.add_callout import AddCallout
from ads_agent.changes.actions.add_keyword import AddKeyword
from ads_agent.changes.actions.add_negative_keyword import AddNegativeKeyword
from ads_agent.changes.actions.add_promotion import AddPromotion
from ads_agent.changes.actions.base import Action, PolicyContext
from ads_agent.changes.actions.change_ad_text import ChangeAdText
from ads_agent.changes.actions.create_ad_group import CreateAdGroup
from ads_agent.changes.actions.create_responsive_search_ad import CreateResponsiveSearchAd
from ads_agent.changes.actions.pause_ad import PauseAd
from ads_agent.changes.actions.pause_keyword import PauseKeyword
from ads_agent.changes.actions.set_campaign_budget import SetCampaignBudget
from ads_agent.changes.actions.set_click_limit import SetClickLimit
from ads_agent.changes.actions.set_keyword_final_url import SetKeywordFinalUrl
from ads_agent.changes.actions.set_search_partners import SetSearchPartners
from ads_agent.changes.actions.update_sitelink_url import UpdateSitelinkUrl
from ads_agent.changes.models import Change

ACTIONS: dict[str, Action] = {
    action.name: action
    for action in (
        AddCallout(),
        AddKeyword(),
        AddNegativeKeyword(),
        AddPromotion(),
        ChangeAdText(),
        CreateAdGroup(),
        CreateResponsiveSearchAd(),
        PauseAd(),
        PauseKeyword(),
        SetCampaignBudget(),
        SetClickLimit(),
        SetKeywordFinalUrl(),
        SetSearchPartners(),
        UpdateSitelinkUrl(),
    )
}

MODEL_ACTIONS = sorted(name for name, action in ACTIONS.items() if action.model_may_propose)


def page_urls(changes: list[Change]) -> set[str]:
    """New URLs that changes want to send people to: each needs a fresh live check."""
    return {
        c.url
        for c in changes
        if c.url and c.action in ACTIONS and ACTIONS[c.action].needs_page_check
    }


__all__ = ["ACTIONS", "MODEL_ACTIONS", "Action", "PolicyContext", "page_urls"]
