# Current custom app using verified official native Gecko

This workflow provides an additional build route for the current custom 0.23.3 app. It leaves the full-source engine build untouched.

## Immutable inputs

- Current app source: `a733d7dd08f3e73095ffe1a2b87d299349c3e745`.
- Official Reynard 0.23.3 source: `337bc70141cbe52f2a6d57ff50f051f12041a53e`.
- Firefox release: `FIREFOX_161_0_RELEASE`, commit `9c70d5d48c866afc2e581d6b7ff6de98a1371d99`.
- Official standard IPA: `https://github.com/minh-ton/reynard-browser/releases/download/0.23.3/Reynard.ipa`.
- Required official IPA SHA-256: `adb83d0d2885b591e06ffc130e8cfb32d825a594903914781b9c559417c42316`.

The engine-native sources, patches, public bridge headers, configuration and link inputs remain identical to the official release. The engine changes are exactly two JavaScript modules. The added Swift dispatcher extension uses the existing native dispatch API. CI rejects any additional engine/bridge input changes or app changes beyond the reviewed source.

## Authentic headers and fresh app compilation

The exact upstream iOS build script supplies all configuration flags. A temporary sibling script replaces its one full-build command with:

```sh
./mach configure
./mach build pre-export
./mach build export
```

The preparation/export tiers generate and install real headers. Small host helpers and generators may compile; the full XUL/native engine compile tier is not requested. Six required headers are verified, including generated `mozilla-config.h` and `ErrorList.h`; exported GeckoView headers must equal their matching patched source. Source and object trees remain present through Xcode so header symlinks resolve.

After export, the verified official IPA supplies the 17 native Gecko payloads and engine resources. The IPA's separate Apple `libswift_Concurrency.dylib` is a Swift 5.5 back-deployment runtime, supplied by Xcode after linking; it is deliberately excluded from Gecko's `dist/bin` so it cannot shadow Xcode's SDK link interface. The final audit still requires all 18 original native payloads, including that Xcode-embedded runtime, to retain their original code/data. The two JavaScript modules are replaced with exact hash-checked output from the patched source tree. The original Swift GeckoView binary and its resource seal are excluded. The current GeckoView wrapper, browser and both extensions are compiled and linked by Xcode 26.6.

The original one-byte `.purgecaches` marker is retained. Firefox's iOS startup checks this marker and invalidates profile startup caches. The already-packaged default-theme registration is removed once during staging and reappended by the unchanged packaging script, leaving exactly one registration.

## Release gates and limitations

The standard unsigned IPA must pass the existing identity/extension checks and an independent native/resource audit. The audit compares all 18 reused native payloads, allowing only signature-related load-command changes; checks all 2,701 mapped resources with only the two expected JavaScript replacements; verifies all 22 executable modes, `.purgecaches`, exact JavaScript hashes/syntax and regenerated framework resource seals.

A separate checkpoint archives the genuine headers with symlinks dereferenced, staged engine, default theme and matching idevice library in a tar that preserves modes and hidden files. It records exact source/toolchain provenance and its SHA-256, allowing a later app-only correction to reuse verified inputs. The final output artifact includes the source identity, official engine IPA hash and a compressed build-provenance report. A completed archive and passing audit establish packaging and compile/link validity; they do not establish iPhone runtime or Google Docs interoperability. Development signing, installation and device testing remain necessary. This route explicitly reuses the verified official native engine; it does not claim a fresh native engine compile.

The separate full-source checkpoint archive workflow also restores and checks the exact `.purgecaches` marker, because the earlier directory artifact transport omitted hidden files by default.

## Exact Swift compatibility runtime after linking

The current app successfully compiled and linked in run `46581622611`, and all Gecko-native/resource/JavaScript/seal gates passed. The separately embedded Swift concurrency runtime retained the same UUID and all 35 section layouts/hashes but differed in another non-signature header/load-command field or padding. The precise cause was not assumed, and the strict native comparison was retained.

The checkpoint recovery workflow links with Xcode's normal SDK interface, then verifies the newly embedded runtime's 35 sections, critical CPU/dependency/build identity and internal signature hashes against the pinned original. It also verifies that the main app is still unsigned and the runtime is outside GeckoView's sealed resource subtree. Only then does it restore the byte-exact original compatibility runtime in the completed archive, retain mode0755 and verify its existing valid signature without re-signing it. The previous runtime and every differing byte/load-command range are saved in provenance. The framework resource seal is checked to remain unchanged.

The final IPA must still pass the original complete 18-payload audit. No section/native code change is accepted, no app-source change is introduced, and the compatibility runtime is never returned to the engine link-input directory. This stage preserves the known official runtime while keeping the correct SDK linking sequence.

## Durable full replay and short checkpoint recovery

The full `build-custom-reynard-reuse.yml` workflow now includes the same reviewed post-link runtime restoration and signature verification as the short recovery workflow. It can recreate genuine headers and the staged engine from the immutable Firefox source and hash-pinned official IPA without relying on any retained Actions checkpoint. A push on a new `fork/0.23.3-reuse-*` branch, or an explicit workflow dispatch for this source revision, invokes that full route.

The `archive-custom-reynard-checkpoint.yml` workflow is the shorter route while its pinned checkpoint remains unexpired. It verifies that checkpoint's source, digest, tar checksum, toolchain, six headers and all staged hashes/modes before rebuilding the app. Its seven-day checkpoint retention is not a permanent dependency of the full replay route.

The durable replay-workflow maintenance commit is source-reviewed separately from the executed delivery commit. Both retain identical current app inputs from `a733d7dd08f3e73095ffe1a2b87d299349c3e745`; no duplicate build is triggered merely by the non-matching maintenance branch name.
