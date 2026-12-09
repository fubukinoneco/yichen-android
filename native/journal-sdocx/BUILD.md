# Android Samsung Notes renderer: corresponding source

The executable is a separate Android program. It receives selected note bytes
on stdin; it is not an Android JNI or in-process library. The renderer and its
adapter are GPL-3.0. The license in this archive is the unchanged upstream
license. The upstream snapshot and registry crate archives retain their own
notices, including font notices. Other Android application components are not
part of this renderer.

The archive contains the adapter and exact Cargo lock, upstream sdocx-cli
v1.0.1 (sdocx library 1.1.0), checksummed archives for the Cargo dependency
closure, and the Windows builder. The upstream archive SHA-256 is
`0445861f257cad676a09184e66add1f7978b33d362a96142ca92db29f76d797e`.

Extract this source archive into a new directory, then run the following from
that directory. Use Python 3.11 or later, the Windows Rust 1.95.0 toolchain with
both `aarch64-linux-android` and `x86_64-linux-android` target libraries, and
the Windows Android NDK r27c (`27.2.12479018`):

```powershell
python -B scripts/journal_sdocx_dist.py --toolchain <rust-toolchain> --ndk <ndk-r27c> --sysroot <rust-android-sysroot>
```

For a conventional Rustup installation, its selected toolchain directory
contains `bin/rustc.exe` and also serves as the sysroot after the target
libraries have been installed. Cargo runs offline and reads only the verified
archive closure, not an external personal cache. No APK signing key is needed.
The builder stages both API 34, 16 KiB-aligned executables and new
corresponding-source assets in `.cache/journal-sdocx/package`.

The Android executable accepts `inspect` or
`render <page> <ink-top|source> <left> <top> <right> <bottom> <maxEdge>`.
Pages are numbered from 1; crop coordinates are normalized to the original
page. Source ZIP contents do not attest to rendering fidelity for every
Samsung Notes variant or execution on any specific device.
