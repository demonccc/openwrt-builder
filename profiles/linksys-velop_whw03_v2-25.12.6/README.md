# Linksys Velop WHW03 v2 — OpenWrt 25.12.6

This profile builds the Linksys Velop WHW03 v2 on the exact OpenWrt 25.12.6 release using the official ImageBuilder.

The public profile ID carries the device and exact OpenWrt version. `METHOD=imagebuilder` remains an implementation detail in `settings` rather than part of the profile name.


## Firmware outputs

- [`ccc.pkg`](ccc.pkg): upstream non-CT drivers/firmware, BATMAN-adv, full WPAD, firmware management, client steering, IRQ balancing and diagnostics.

```ini
BUILD_BASE=false
VARIANTS=ccc
```

Only CCC is produced by default. An explicit `--variant base` override can request a base image.

Variants are independent. The outputs listed above are selected by `settings` when no override is supplied. See [variant configuration](../../docs/profiles.md#firmware-variants) and [build commands](../../docs/usage.md#select-firmware-variants).
