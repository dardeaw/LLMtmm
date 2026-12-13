# Changelog

## 0.2.0
- Version bump for the self-update end-to-end verification release.

## 0.1.0
- Self-update ported from OpenCodeMgr: `version.txt` is the single version source;
  startup checks GitHub semver tags (`gh api` -> `git ls-remote` -> public REST),
  shows a bell badge in the header, and a clean git checkout can apply the update
  with a fast-forward pull followed by a restart. Docker deployments check-only.
- Manual-update guidance in the dialog when auto-apply is not available.
- i18n: added the new update strings to all 7 UI languages; filled pre-existing
  gaps (zh-Hans via OpenCC traditional->simplified, ja/ko/de/fr/es fragments).
- GIF/provider hardening inherited from the working tree (scrape, episode groups).
