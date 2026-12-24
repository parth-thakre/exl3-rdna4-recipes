# Packaging EXL3 Companion

One command, `exl3-companion`, and three packages of it for x86-64 Linux. It needs an RX 9070 or RX 9070 XT, and Docker or
Podman.

| Package | For | Install |
|---|---|---|
| `EXL3-Companion-x86_64.AppImage` | any distribution; includes Python | `chmod +x` it, then double-click |
| `exl3-companion-*.rpm` | Fedora | `sudo dnf install ./exl3-companion-*.rpm` |
| `exl3-companion_*.deb` | Debian 12+, Ubuntu 24.04+ | `sudo apt install ./exl3-companion_*.deb` |

The `.rpm` and `.deb` need Python 3.11 or newer, so use the AppImage on Ubuntu 22.04. Where FUSE is missing, unpack the
AppImage with `--appimage-extract` and run `squashfs-root/AppRun`.

## Commands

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

## Building

```bash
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
2. Push the tag `companion-v<version>`. `.github/workflows/companion-release.yml` tests, builds and publishes. A version
   with a hyphen, such as `1.2.0-rc1`, becomes a pre-release and doesn't replace the latest one.

Packages hold only files that git tracks, so `git add` a new file before you build.

## Phase 2: Tauri

The page, the service and its API stay as they are:

- The window loads `http://127.0.0.1:8097/#c=<code>`. It gets the code from `POST /api/system/launch-code`, with the token
  from `~/.local/state/exl3-rdna4/control.token` in the `X-EXL3-Token` header, after checking that the port is this user's.
- `exl3-companion daemon` becomes the sidecar. Keep starting it outside the window's process tree, as `open` does, so that
  closing the window doesn't stop it.
- Tauri's tray replaces `packaging/tray`; its menu logic (`View` in `src/main.rs`) can move over.
