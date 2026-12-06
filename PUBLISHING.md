# Publishing ControlMyPhone AI

## 1. GitHub releases (free, works today)

1. The workflows live in `.github/workflows/`.
2. Create a tag: `git tag v0.2.0 && git push --tags`.
3. GitHub Actions builds and attaches to the release:
   - `ControlMyPhone-Windows.exe`, `ControlMyPhone-macOS`, `ControlMyPhone-Linux` (desktop app)
   - `ControlMyPhone.apk` (Easy Mode phone app)

### Signing key (important)
The APK must always be signed with **the same key**, or phones can't update it.
Your key is in `~/.controlmyphone/android-build/controlmyphone-release.keystore` (password `controlmyphone` by default).
Back it up somewhere safe. For GitHub Actions add repository secrets `PB_KEYSTORE_BASE64` and
`PB_KEYSTORE_PASS` (see `release.yml`).

## 2. Why Android shows "App blocked to protect your device"

Google Play Protect blocks apps that are installed from a browser **and** ask for the Accessibility
service, because scammers use the same trick. Our app does nothing harmful, but Play Protect can't know that.

For testing today:
- Play Store app → profile picture → **Play Protect** → ⚙️ → turn off **Scan apps with Play Protect** →
  install the APK → turn the scan back on afterwards.
- Or install it over USB with `adb install ControlMyPhone.apk` (Play Protect is not involved).

The real fix for everyone is publishing on Google Play (below): Play-installed apps are trusted.

## 3. Google Play Store

What Google requires (check the current rules in Play Console, they change):
- A **Google Play developer account** (one-time USD 25 fee, identity verification).
- New **personal** accounts must run a **closed test with at least 12 testers for 14 days** before
  they can publish to everyone.
- An **Android App Bundle (.aab)**, target SDK at the current required level, app icon, screenshots,
  short + full description, and a **privacy policy URL**.
- Because the app uses the **Accessibility API**, the Play Console **Permissions declaration** form:
  explain the core feature ("lets the user's own AI assistant operate the phone on request"), show the
  in-app disclosure (the app already shows one before the switch), and upload a short video of the flow.
  Google reviews these strictly; the app must not collect data and must be honest in the listing.

Suggested listing:
- **Title:** ControlMyPhone AI – Let AI use your phone
- **Short description:** Connect your Android phone to Claude, Cursor & other AI assistants. Free & open source.
- **Category:** Tools
