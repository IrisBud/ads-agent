"""What changed in the ads, and whether it helped.

Google forgets changes after 30 days, so Ads Agent keeps them (``store``). ``edits`` turns
Google's change history into plain facts, ``history`` groups them and compares the days before
and after each one, and ``verdict`` holds the rule that says "it helped" or "not worth it".
"""
