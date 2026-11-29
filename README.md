# unifi-doorbell-notifier

Desktop notification + sound when a UniFi Protect doorbell is pressed.

It uses the **official UniFi Protect Integration API** (API key, JSON
WebSocket at `/proxy/protect/integration/v1/subscribe/events`), so it needs a
Protect version that ships the Integration API.

- instant notification (libnotify / `notify-send`), updated with a camera
  snapshot as soon as it is fetched
- clicking the notification opens the camera in the Protect web UI
- sound via `pw-play` / `paplay` (or any command you configure), repeated
  until the notification is closed (2 minutes at most); any audio file, or
  a sound name from a freedesktop sound theme (`--list-sounds`)
- automatic reconnection with exponential backoff, WebSocket heartbeat
- de-duplication of repeated messages and rapid re-presses
- standard TLS verification, or certificate pinning for consoles with a
  self-signed certificate

## Install

### Arch Linux

```sh
make arch
sudo pacman -U dist/unifi-doorbell-notifier-*-any.pkg.tar.zst
```

### Debian / Ubuntu

On a Debian host (needs `build-essential debhelper dh-python
pybuild-plugin-pyproject python3-all python3-hatchling`):

```sh
make deb
```

or from any host with docker (`DEBIAN_IMAGE` defaults to `debian:trixie`):

```sh
make deb-docker
sudo apt install ./dist/unifi-doorbell-notifier_*_all.deb
```

Both package targets build the **committed** tree (`git archive HEAD`, or the
current checkout for `make deb`). The version lives in
`src/unifi_doorbell_notifier/__init__.py`; `make set-version VERSION=x.y.z`
writes it there and propagates it to `packaging/arch/PKGBUILD`,
`debian/changelog` and `man/unifi-doorbell-notifier.1` (plain
`make set-version` propagates the current one). `make` refuses mismatched
versions.

`make release` publishes a GitHub release from a clean, committed tree: it
builds the source tarball and the Arch and Debian packages, tags HEAD as
`v<version>`, pushes the tag to `GIT_REMOTE` (default `origin`) and creates
the release with `gh`, using the top `debian/changelog` entry as notes.
Push the branch first, the release only pushes the tag.

### Without a package

```sh
uv tool install .            # or: pipx install .
```

The service file runs `/usr/bin/unifi-doorbell-notifier`; in this case
override it with `systemctl --user edit unifi-doorbell-notifier`:

```ini
[Service]
ExecStart=
ExecStart=%h/.local/bin/unifi-doorbell-notifier
```

## Configure

1. In Protect: *Settings → Control Plane → Integrations → Create API key*.
2. Store it:
   ```sh
   mkdir -p ~/.config/unifi-doorbell-notifier
   install -m 600 /dev/null ~/.config/unifi-doorbell-notifier/api_key
   $EDITOR ~/.config/unifi-doorbell-notifier/api_key
   cp config.example.toml ~/.config/unifi-doorbell-notifier/config.toml
   ```
   Packages ship the example as
   `/usr/share/doc/unifi-doorbell-notifier/config.example.toml` (Arch) or
   `/usr/share/doc/unifi-doorbell-notifier/examples/config.example.toml` (Debian).
3. Set up TLS:
   - If the console has a certificate from a public CA (e.g. Let's Encrypt),
     set `host` to the name on the certificate (not the IP) and leave
     `tls_fingerprint` empty: the certificate is verified against the system
     CA store. Do not pin such a certificate, its fingerprint changes on
     every renewal.
   - If the console uses its default self-signed certificate, pin it:
     ```sh
     unifi-doorbell-notifier --fingerprint 192.168.1.1
     ```
     and put the result in `tls_fingerprint`. Re-run it if the console
     regenerates its certificate.

## Try it

```sh
unifi-doorbell-notifier --test        # fake ring: notification + sound
unifi-doorbell-notifier --test ID     # same, clicking it opens camera ID (see --dump)
unifi-doorbell-notifier --list-sounds # sound names usable in sound.file
unifi-doorbell-notifier --dump        # print raw events, press the doorbell to see them
unifi-doorbell-notifier -v            # run in the foreground with debug logs
```

## Run as a service

The packages install the unit in `/usr/lib/systemd/user/` but do not enable
it, since it needs your configuration first:

```sh
systemctl --user enable --now unifi-doorbell-notifier
journalctl --user -u unifi-doorbell-notifier -f
```

It is a *user* service on purpose: it needs your session bus (notifications)
and your PipeWire/PulseAudio server (sound).

## Documentation

`man unifi-doorbell-notifier` (installed by the packages, or
`man -l man/unifi-doorbell-notifier.1` from the source tree) describes all
options and configuration keys.

## License

GPL-2.0-or-later, see `LICENSE`.
