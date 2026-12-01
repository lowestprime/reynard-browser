# Reynard 0.23.3 custom build

This branch starts at upstream `337bc70141cbe52f2a6d57ff50f051f12041a53e` (Reynard 0.23.3, Firefox 161.0). It ports the custom features that remain absent from upstream, preserving the newer engine, text input, session recovery, import/export, downloads and extension implementations.

## Retained custom features

- **Appearance:** System, Day, Night and OLED Black; High Contrast, Blue, Orange, Green, Purple and validated custom hexadecimal/color-picker accents. Existing fork appearance preference keys are retained. OLED affects native browser surfaces, not arbitrary website colors. Native theme refresh does not detach or recreate Gecko views.
- **Page Zoom:** a persistent discrete slider with live percent, plus/minus and reset, using upstream Gecko `browsingContext.fullZoom` and existing per-site/global storage. Presets are 50, 75, 85, 90, 100, 110, 115, 125, 150, 175, 200, 250 and 300 percent. Both historical and upstream preset values remain valid. The old global zoom preference migrates only when the new persisted key has not been set.
- **Google Docs:** Compatibility settings include an independent switch, enabled by default as in the previous custom release. It scopes desktop user-agent/viewport and the native gesture bridge to HTTPS `docs.google.com` and its subdomains. The top-level Gecko actor checks the scheme, host and frame again before acting. Reload the Docs tab after changing the setting.
- **Docs gestures:** one-finger two-axis wheel-style scrolling, pinch-to-Page-Zoom and long-press context-menu/native fallback. The outermost 20 points are reserved for browser history gestures. Compatibility gestures do not recognize simultaneously with other native gestures.
- **Docs clipboard:** explicit Copy, Paste and **Paste Markdown Source** fallback actions. Only an explicit paste action reads pasteboard text. iOS paste permission may be requested. Synthetic events can be rejected by the editor; rich Markdown conversion is not promised. An unsupported paste leaves the document untouched instead of sending misleading input notifications.

- **Legacy history CSV:** import the previous fork's `Title,URL,Last Visited` files directly from Files, including CSVs inside ZIP archives. **Export History as CSV…** writes a standalone file on the device. The streamed parser handles escaped quotes, multiline titles, Unicode and BOM; imports reuse upstream transactions and exact native visit duplicate detection. Optional redirect and raw timestamp columns preserve current exports without changing the first three legacy columns. Upstream JSON/HTML/ZIP/add-on transfer remains available.
- **Local search:** offline domain, bookmark, history and open-tab matches remain visible when online suggestions are disabled. The online preference and private-mode preference gate the actual network request; a short debounce and cancellation discard outdated queries.

## Build and install

Push to `fork/0.23.3-custom-*` or run **Build Custom Reynard IPA** for a full engine build. The app-only follow-up branch `fork/0.23.3-app-*` runs **Archive Custom Reynard From Verified Gecko**, checks the exact source commit and unchanged engine inputs, and reuses that build's Gecko checkpoint. The workflow follows the current upstream macOS 26/Xcode 26.6 pipeline, runs a Swift syntax gate before compiling Gecko, and creates the standard unsigned `Reynard.ipa`. It uses no signing certificate or private key. The artifact includes the source commit and SHA-256 file. A Gecko dist checkpoint is retained to avoid discarding the expensive engine build if app archiving needs repair.

The standard package still requires a supported **development-signed** installation and both extensions. This fork does not grant JIT, bypass signing expiration, or make distribution certificates compatible. Keep `Reynard Helper.appex` and `OpenIn.appex`; do not use a TrollStore or jailbroken variant on an unsupported device.

## Validation and limits

The two custom Gecko patches were applied cleanly after the current upstream patches to the exact Firefox 161.0 release files. Both resulting JavaScript modules passed syntax checks, and nine cases exercised the actual host/protocol/top-frame gate. The workflow and release-verifier syntax were checked locally. The current workspace has no Apple SDK, so a successful cloud Xcode archive is required before calling the new IPA built.

A green archive validates compilation and package structure. Physical iPhone testing is still necessary for Docs canvas scrolling, horizontal gestures, pinch zoom, context menus, copy/paste, iOS paste consent, editor selection, keyboard placement, dynamic toolbars, theme changes, session recovery and iOS 27.3 Beta 2 compatibility. No real-device validation is implied by this source port.

## Physical-device acceptance checks

1. Confirm the app version/build matches the artifact and both app extensions survived signing. Open an ordinary page and install/test one add-on.
2. Toggle System, Day, Night and OLED while a page remains open; change Blue to Orange to Custom and back. Confirm chrome updates immediately without a blank web view; restart and confirm persistence.
3. Use slider, plus/minus and reset at 75, 85, 90, 100, 110, 115, 150 and 200 percent. Test a second host, rotation, relaunch and two tabs on the same host.
4. On a disposable Google Doc, test vertical/horizontal swipes, reserved screen edges, pinch, long press, copy and plain/Markdown-source paste with permission allowed and denied. Confirm non-Docs pages retain native gestures and desktop policy.
5. Disable online suggestions and verify offline domain/bookmark/history/open-tab matches still appear; repeat in private mode. Import a legacy CSV containing commas, quotes and multiline titles, export it and reimport to verify duplicate reporting.
6. Test keyboard show/hide with a long Doc and an ordinary input, background/foreground and a deliberately reloaded tab. Report engine/editor-specific failures rather than interpreting a successful build as proof of behavior.
