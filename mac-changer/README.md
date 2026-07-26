# mac-changer

A cross-platform MAC address changer written in Go. Supports macOS, Linux,
and Windows (Windows path is implemented but **not tested**). Generates
realistic-looking MAC addresses using the IEEE OUI vendor registry, or
locally-administered addresses per RFC 7042.

## Build

```sh
cd mac-changer
go build -o mac-changer ./cmd/mac-changer
```

Cross-compile:

```sh
GOOS=linux  go build -o mac-changer-linux  ./cmd/mac-changer
GOOS=windows go build -o mac-changer.exe   ./cmd/mac-changer
```

> Note: building requires Go 1.22+. If your installed Go is older than 1.22.4
> and you are on a recent macOS, link the binary with a newer toolchain via
> `GOTOOLCHAIN=go1.23.x go build ...` to avoid a dyld LC_UUID load error.

## Usage

```sh
sudo ./mac-changer                          # auto-detect iface + realistic MAC
sudo ./mac-changer -iface en0               # pick iface, auto MAC
sudo ./mac-changer -iface en0 -mac 02:11:22:33:44:55
sudo ./mac-changer -iface en0 -mode local   # 02:xx locally-administered
sudo ./mac-changer -iface en0 -mode keep-oui # keep vendor prefix, randomize suffix

./mac-changer -list-ifaces                  # show interfaces, no privileges needed
./mac-changer -print-oui 10                 # show 10 random OUI entries
./mac-changer -dry-run -iface en0           # print what would happen
./mac-changer -refresh-oui                  # force re-download of OUI registry
```

### Flags

| Flag           | Default      | Description                                                  |
| -------------- | ------------ | ------------------------------------------------------------ |
| `-iface`       | (auto)       | Target interface; auto-detected if empty.                    |
| `-mac`         | (auto)       | New MAC; auto-generated per `-mode` if empty.                |
| `-mode`        | `realistic`  | `realistic` \| `local` \| `keep-oui` (only when `-mac` empty). |
| `-list-ifaces` | false        | List interfaces and exit.                                    |
| `-dry-run`     | false        | Print actions without executing.                             |
| `-refresh-oui` | false        | Force OUI registry re-download.                              |
| `-print-oui N` | 0            | Print N random OUI entries and exit.                         |

### Exit codes

| Code | Meaning                                  |
| ---- | ---------------------------------------- |
| 0    | Success                                  |
| 1    | Generic error                            |
| 2    | Not running as root / Administrator      |
| 3    | Interface not found                      |
| 4    | Invalid MAC address                      |
| 5    | OUI registry download / cache failure    |

## Privileges

Changing a MAC address requires elevated privileges on every OS:

- **macOS / Linux**: run with `sudo`.
- **Windows**: run from an elevated (Administrator) terminal.

The non-`sudo` invocation will exit with code 2 before changing anything.

### Linux caveats (NetworkManager / systemd-networkd)

Most modern desktop Linux distributions manage network interfaces with
NetworkManager or systemd-networkd. These services store their own MAC policy
(`wifi.cloned-mac-address`, `*.link` files) and may **overwrite** the
MAC immediately after `ip link set up` re-enables the interface — making the
change appear not to stick.

- Wi-Fi interfaces: changing the MAC while associated will usually fail with
  `EBUSY`; disconnect first (`nmcli device disconnect <iface>` or
  `iw dev <iface> disconnect`), change, then reconnect.
- If you need the change to persist under a managed system, either stop the
  manager first (`systemctl stop NetworkManager`, change, start), or set the
  cloned-MAC policy in the manager's configuration rather than using this tool.

This tool performs the raw `ip link set ... down/address/up` sequence and does
not stop or query NetworkManager. Use `-dry-run` first to inspect the actions.

## OUI cache

The IEEE OUI registry (~6.5 MB) is downloaded once from
`https://standards-oui.ieee.org/oui/oui.txt` and cached under:

| OS      | Path                                                  |
| ------- | ----------------------------------------------------- |
| macOS   | `~/Library/Caches/mac-changer/{oui.txt, oui.gob}`     |
| Linux   | `~/.cache/mac-changer/{oui.txt, oui.gob}`             |
| Windows | `%LocalAppData%\mac-changer\{oui.txt, oui.gob}`       |

The cache auto-refreshes after 30 days, or immediately with `-refresh-oui`.

## Windows usage (untested)

Windows does not support in-kernel MAC changes; the spoof is written to the
NIC's registry key and applied via an adapter disable/enable cycle.

1. Open Device Manager -> Network adapters -> your adapter -> Details ->
   "Driver key". The trailing component is the instance ordinal subkey
   (e.g. `0001`, `0002`), NOT the NIC GUID. The actual NIC GUID is stored as
   the `NetCfgInstanceId` value *inside* that subkey.
2. Pass the adapter name and the ordinal subkey together:

```powershell
./mac-changer.exe -iface "Ethernet 1:0001"
```

The Windows backend writes
`HKLM\SYSTEM\CurrentControlSet\Control\Class\{4D36E972-E325-11CE-BFC1-08002BE10318}\<subkey>\NetworkAddress`
as a 12-hex-digit uppercase `REG_SZ`, then runs
`netsh interface set interface "<name>" disable` and `enable` (with a short
delay between the two so the NDIS state machine can quiesce).

> The Windows path was written against documented behavior but is **not
> tested**. Please verify on a throwaway VM before relying on it.

## Project layout

```
mac-changer/
  cmd/mac-changer/main.go          # CLI entrypoint
  cmd/mac-changer/backend_*.go     # per-OS backend selection
  internal/iface/iface.go          # interface enumeration / auto-detect
  internal/mac/mac.go              # MAC generation + validation
  internal/oui/oui.go              # IEEE OUI download / cache / random pick
  internal/platform/               # OS-specific ChangeMAC backends
    platform.go                    # shared Backend interface + DryRun
    platform_darwin.go
    platform_linux.go
    platform_windows.go            # untested
    wifi_darwin.go                 # detect Wi-Fi iface for disassociation
    wifi_linux.go
    wifi_windows.go
```

## Verification commands

```sh
cd mac-changer
go vet ./...
go build -o /tmp/mac-changer ./cmd/mac-changer
GOOS=linux   go build ./cmd/mac-changer
GOOS=windows go build ./cmd/mac-changer

# Safe runtime smoke tests (no privileges, no MAC change):
/tmp/mac-changer -list-ifaces
/tmp/mac-changer -print-oui 5
/tmp/mac-changer -dry-run -iface en0
```