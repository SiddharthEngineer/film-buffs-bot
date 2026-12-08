"""The info card's version.

Bump CARD_VERSION when the card layout changes; every post's card (and tags) is
refreshed once at startup (MovieService.refresh_old_cards).
"""
from __future__ import annotations

# 2: "Post-watch discussion" label + no-spoilers reminder; 3: no 👍 footer;
# 4: no button, the reminder links the #post-watch post (Phase 18);
# 5: the whole reminder line is the link, no arrow
# 6: "Added by" shows the member's name, not a mention (Phase 19)
# 7: one #movies forum: no reminder; former #post-watch starters become info
#    cards; tags gain the status tags and 📓 Reviews
CARD_VERSION = 7
