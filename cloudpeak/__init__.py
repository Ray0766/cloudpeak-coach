"""cloudpeak - a TFT data platform with optional in-game reference (Riot's standalone client, Windows).

Every desktop session starts with public data, local plans and past records only. The following
game observation runs only after an explicit opt-in for this session.

What it reads: the game window, by plain screen capture and OCR (the stage, gold, level, experience, the shop
and its odds, health and streak; the augment offer and the picked augments; the item bench, the armory, the
next-opponent marks), and the two files the client itself writes (its log: purchases, star-ups, phases; its
end-of-game statistics: the eight boards and their health, rewritten every combat round). Public statistics
and guides (DataTFT, MetaTFT, Blitz, TFT Academy, OP.GG; icons from CommunityDragon) are downloaded and cached.

What it shows, from the current state of the game: a target comp and its alternatives, the economy and tempo
call, which shop units to buy and how far to roll, where the held items fit, the ranking of an augment offer
and the opponents' boards - on a local web page (the full view) and in a small always-on-top strip over the
game. After a game: a review page, and ``replaygame``, which plays recorded games through today's code. The
optional AI coach on the review page is the only call to a language model: one request when the player asks
a question, with the player's own key and that game's anonymised record.

What it never does: send input to the game (no synthesized mouse or keyboard; the strip's buttons are clicks
on the tool's own window and change the tool's own plan), read the game's memory, inject into or hook the
client, or evade anti-cheat. Apart from a coach question it uploads nothing.
"""

__version__ = "0.3.3"
