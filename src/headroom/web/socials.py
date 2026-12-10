"""The makers' social links, shown in every page's footer (Sam, 8 Dec).

The footer is Uiverse's "hover for social" grid by Praashoo7: a card per platform, hidden under
"HOVER FOR SOCIAL" until hovered or tabbed to. Only platforms in `LINKS` get a card, so to add
one, add its line there: every platform in `PLATFORMS` already has its icon in
`templates/_socials.html`. GitHub only for now; Sam adds the others before 13 Dec.

A link only opens when clicked, in a new tab, and sends no referrer: nothing leaves the
computer on its own.
"""

from __future__ import annotations

# Every platform the grid has an icon for, in the grid's order, and its name for screen readers.
PLATFORMS: dict[str, str] = {
    "instagram": "Instagram",
    "twitter": "X (Twitter)",
    "dribbble": "Dribbble",
    "codepen": "CodePen",
    "uiverse": "Uiverse",
    "discord": "Discord",
    "github": "GitHub",
    "telegram": "Telegram",
    "reddit": "Reddit",
}

# (platform, full https link, what a screen reader says). The profile, never the repository,
# which is private.
LINKS: list[tuple[str, str, str]] = [
    ("github", "https://github.com/SamSto4", "Sam on GitHub"),
]


def cards() -> list[dict[str, str]]:
    """The cards to draw: known platforms with an https link, in the grid's order."""
    given = {name: (url, label) for name, url, label in LINKS if name in PLATFORMS and url.startswith("https://")}
    return [{"name": name, "url": given[name][0], "label": given[name][1]} for name in PLATFORMS if name in given]
