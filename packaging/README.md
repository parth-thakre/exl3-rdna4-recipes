# Install RDNA4 Lab on Linux

Get one x86-64 package from [GitHub Releases](https://github.com/parth-thakre/exl3-rdna4-recipes/releases). You'll need Docker or Podman to run a model. The inference container and weights download separately when you choose a model.

| Distribution | File | Terminal install or launch |
|---|---|---|
| x86-64 Linux | `RDNA4-Lab-x86_64.AppImage` | `chmod +x RDNA4-Lab-x86_64.AppImage && ./RDNA4-Lab-x86_64.AppImage` |
| Fedora | `RDNA4-Lab-x86_64.rpm` | `sudo dnf install ./RDNA4-Lab-x86_64.rpm` |
| Debian 12+, Ubuntu 24.04+ | `RDNA4-Lab-amd64.deb` | `sudo apt install ./RDNA4-Lab-amd64.deb` |

To verify a download, save `SHA256SUMS` from the same release alongside the file. Run `sha256sum --check --ignore-missing SHA256SUMS` in that directory and check for `OK` next to your package.

The RPM and DEB need Python 3.11 or newer. Launch **RDNA4 Lab** from your app menu after installation. The AppImage includes Python and runs directly. If FUSE is unavailable, run `./RDNA4-Lab-x86_64.AppImage --appimage-extract` and open `squashfs-root/AppRun`. Keep the extracted folder in place.

[Choose a model and connect your apps](../docs/companion.md#pick-your-first-model)

## Commands

The installed command and package name remain `exl3-companion`. For the AppImage, replace the command name below with `./RDNA4-Lab-x86_64.AppImage`. From a checkout, use `packaging/exl3-companion`.

| Command | What it does |
|---|---|
| `exl3-companion open` | starts the service if needed, opens the page and shows the tray icon. The app menu runs this |
| `exl3-companion stop` | stops the service and the tray icon; a running model stays up |
| `exl3-companion stop --all` | stops the model and chat too, like Quit in the tray |
| `exl3-companion status` | says what is running; exit code 3 if the service isn't |
| `exl3-companion daemon`, `tray` | run one of them in the foreground |

- **The service** runs as the user unit `exl3-companion` (`journalctl --user -u 'exl3-companion*'`; after a restart it may have a number at the end). Without systemd it is a
  background process that logs to `~/.local/state/exl3-rdna4/companion.log`.
- **Port 8097 is fixed**, because apps are set up to use it. If `tabby_telemetry.py` has it, `open` asks before stopping it
  (`open --replace` doesn't ask). If something else has it, `open` says what.
- **After an update**, `open` replaces an older running service without touching the model. While a request or a task is
  running, or if the service doesn't say, it waits until the next time you open it.
- **The page's right to make changes** comes from a code in its address (`#c=…`) that works once, within 30 seconds. A
  bookmark or a second tab is read-only; open the app again for a new code. The lasting token stays in
  `~/.local/state/exl3-rdna4/control.token`.
- **The tray icon** needs a desktop with a tray. Stock GNOME has none; opening the app again always brings back the page.
- **Nothing starts at login.** For your own autostart entry, use the AppImage's own path, not one under `/tmp/.mount_*`.

## Remove the app

Quit the app from the tray or run the launcher with `stop --all` first. Delete the AppImage or remove `exl3-companion` with your package manager. Downloaded weights, container images, and user settings stay on disk.

## Building

A full build needs Git, Bash, curl, file, Rust with the `x86_64-unknown-linux-musl` target, and [nFPM](https://github.com/goreleaser/nfpm/releases). Run from the repository root. The local build never pushes a tag or publishes downloads.

```bash
packaging/build_release.sh              # all three packages, checksums, and release notes
packaging/build_appimage.sh             # needs cargo, curl and git
packaging/build_packages.sh             # also needs nfpm: https://github.com/goreleaser/nfpm/releases
packaging/build_appimage.sh --dry-run   # only assemble the AppDir, without downloading or compiling
python3 packaging/test_packaging.py
(cd packaging/tray && cargo test)
```

Packages land in `packaging/dist/`. Python, appimagetool and the AppImage runtime are pinned by SHA-256 in
`build_appimage.sh`. A local `exl3-tray` needs your glibc or newer; set `TRAY_TARGET=x86_64-unknown-linux-musl` for a static
one, as releases do.

From a checkout, `packaging/exl3-companion open` works without building anything. The tray icon appears once
`cargo build --release` has run in `packaging/tray`.

## Releasing

1. Set the new version in `serve/tabby_telemetry.py` (`VERSION`) and `packaging/tray/Cargo.toml`, then run `cargo check` in
   `packaging/tray` to update its lock file. `open` compares this number, so every release needs a new one.
2. Write `packaging/releases/<version>.md`. Check the profiles, benchmarks, and pinned inference image against the code being released. Run `.github/scripts/check_image.sh` with the pinned image commit available locally.
3. Run `packaging/build_release.sh` and check the files in `packaging/dist/`. A manual run of the `companion-release` workflow also builds and tests packages without publishing a release.
4. When ready to publish, push the tag `companion-v<version>`. The workflow rebuilds, verifies the checksums and publishes the three packages with the release notes. A version with a hyphen, such as `1.2.0-rc1`, becomes a pre-release and keeps the last stable version as latest.

Packages hold only files that git tracks, so `git add` a new file before you build.

## Phase 2: Tauri

The page, the service and its API stay as they are:

- The window loads `http://127.0.0.1:8097/#c=<code>`. It gets the code from `POST /api/system/launch-code`, with the token
  from `~/.local/state/exl3-rdna4/control.token` in the `X-EXL3-Token` header, after checking that the port is this user's.
- `exl3-companion daemon` becomes the sidecar. Keep starting it outside the window's process tree, as `open` does, so that
  closing the window doesn't stop it.
- Tauri's tray replaces `packaging/tray`; its menu logic (`View` in `src/main.rs`) can move over.
