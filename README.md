# uidb-notifier

Desktop notification + sound when a UniFi Protect doorbell is pressed.

It uses the **official UniFi Protect Integration API** (API key, JSON
WebSocket at `/proxy/protect/integration/v1/subscribe/events`), so it needs a
Protect version that ships the Integration API.

- instant notification (libnotify / `notify-send`), updated with a camera
  snapshot as soon as it is fetched
- sound via `pw-play` / `paplay` (or any command you configure)
- automatic reconnection with exponential backoff, WebSocket heartbeat
- de-duplication of repeated messages and rapid re-presses
- standard TLS verification, or certificate pinning for consoles with a
  self-signed certificate

## Install

### Arch Linux

```sh
make arch
sudo pacman -U dist/uidb-notifier-*-any.pkg.tar.zst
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
sudo apt install ./dist/uidb-notifier_*_all.deb
```

Both package targets build the **committed** tree (`git archive HEAD`, or the
current checkout for `make deb`). Bump the version in
`src/uidb_notifier/__init__.py`, `packaging/arch/PKGBUILD` and
`debian/changelog` together; `make` refuses mismatched versions.

### Without a package

```sh
uv tool install .            # or: pipx install .
```

The service file runs `/usr/bin/uidb-notifier`; in this case override it with
`systemctl --user edit uidb-notifier`:

```ini
[Service]
ExecStart=
ExecStart=%h/.local/bin/uidb-notifier
```

## Configure

1. In Protect: *Settings → Control Plane → Integrations → Create API key*.
2. Store it:
   ```sh
   mkdir -p ~/.config/uidb-notifier
   install -m 600 /dev/null ~/.config/uidb-notifier/api_key
   $EDITOR ~/.config/uidb-notifier/api_key
   cp config.example.toml ~/.config/uidb-notifier/config.toml
   ```
   Packages ship the example as
   `/usr/share/doc/uidb-notifier/config.example.toml` (Arch) or
   `/usr/share/doc/uidb-notifier/examples/config.example.toml` (Debian).
3. Set up TLS:
   - If the console has a certificate from a public CA (e.g. Let's Encrypt),
     set `host` to the name on the certificate (not the IP) and leave
     `tls_fingerprint` empty: the certificate is verified against the system
     CA store. Do not pin such a certificate, its fingerprint changes on
     every renewal.
   - If the console uses its default self-signed certificate, pin it:
     ```sh
     uidb-notifier --fingerprint 192.168.1.1
     ```
     and put the result in `tls_fingerprint`. Re-run it if the console
     regenerates its certificate.

## Try it

```sh
uidb-notifier --test     # fake ring: notification + sound
uidb-notifier --dump     # print raw events, press the doorbell to see them
uidb-notifier -v         # run in the foreground with debug logs
```

## Run as a service

The packages install the unit in `/usr/lib/systemd/user/` but do not enable
it, since it needs your configuration first:

```sh
systemctl --user enable --now uidb-notifier
journalctl --user -u uidb-notifier -f
```

It is a *user* service on purpose: it needs your session bus (notifications)
and your PipeWire/PulseAudio server (sound).

## License

GPL-2.0-or-later, see `LICENSE`.
