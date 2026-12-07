# Generic x86/64 — OpenWrt snapshot

This profile follows OpenWrt `main` and builds the broad `full-source` package universe for generic x86/64.

The `snapshot` suffix is reserved for the real OpenWrt development snapshot. Stable release lines use `X.Y`, for example `25.12`, while exact releases use `X.Y.Z`.


## Firmware outputs

- Base: OpenWrt device defaults, with hardware patches when applicable.
- `mesh.pkg`: BATMAN-adv and full WPAD.
- `extended.pkg`: networking, USB storage, MQTT and utilities, without mesh.

Variants are independent. See [profile reference](../../docs/profiles.md) for selection and release naming.
