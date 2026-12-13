# Patch status in the updater (design)

**Why.** See inside the app which patches the build really applied, as on the
site's Patches section, without opening the site.

**What.** The "About this build" screen gets a "Patch status" card with the
site's summary ("включено 115, пропущено 1, выключено 8"). It opens a page with
three collapsed groups (on / skipped / off). Inside a group every patch is a
name; tapping the name expands its description (ru/en by phone language).
Back returns to the main page.

**Data.** `scripts/build_site.py` adds `patches` to `docs/feed/<slug>.json`
(`name`, `status` on|skipped|off, `description_ru`, `description_en`, `ours`),
in the site's order. Schema stays 1; the field is optional, so older updaters
ignore it and a feed without it hides the card. Option values of the source
patches (On/Off inside the patched app) are not known to the pipeline and are
out of scope: "On" here means "applied".

**Approaches.** (1) patch list in the feed, written by the site build (chosen:
the site already knows names, descriptions, skipped); (2) ship the list inside
the APK at patch time (stale after a rebuild, needs patch-time introspection);
(3) read it from the release notes on the device (extra request, parsing).

**Limits.** The feed describes the newest build; when an update is waiting the
page says which version the list is for. Updater patch version bumped to 1.9.0.
