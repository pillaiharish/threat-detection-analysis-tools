package iface

import (
	"fmt"
	"net"
	"strings"
)

// Info is a snapshot of one network interface relevant to the MAC changer.
type Info struct {
	Name         string
	HardwareAddr string
	Up           bool
	Loopback     bool
}

func fromInterface(i net.Interface) Info {
	hw := ""
	if i.HardwareAddr != nil {
		hw = i.HardwareAddr.String()
	}
	return Info{
		Name:         i.Name,
		HardwareAddr: hw,
		Up:           i.Flags&net.FlagUp != 0,
		Loopback:     i.Flags&net.FlagLoopback != 0,
	}
}

// List returns all interfaces on the host.
func List() ([]Info, error) {
	ifaces, err := net.Interfaces()
	if err != nil {
		return nil, fmt.Errorf("enumerate interfaces: %w", err)
	}
	out := make([]Info, 0, len(ifaces))
	for _, i := range ifaces {
		out = append(out, fromInterface(i))
	}
	return out, nil
}

// virtualPrefixes lists name prefixes of common virtual / software-managed /
// internal interfaces that Default() should avoid picking automatically. The
// user can still target them explicitly via -iface.
var virtualPrefixes = []string{
	"docker", "veth", "virbr", "br-", "vboxnet", "vmnet",
	"tun", "tap", "utun", "wg", "ovpn", "ppp",
	"anpi", "ap", "bridge", "llw", "awdl", "gif", "stf", "xhc",
}

func isVirtual(name string) bool {
	low := strings.ToLower(name)
	for _, p := range virtualPrefixes {
		if strings.HasPrefix(low, p) {
			return true
		}
	}
	// Generic bridge aliases like "br0" (no dash) are also virtual.
	if strings.HasPrefix(low, "br") && len(low) > 2 && low[2] >= '0' && low[2] <= '9' {
		return true
	}
	return false
}

// usable reports whether i is a candidate for auto-detection: up, not
// loopback, has a 6-byte EUI-48 hardware address, and (when allowVirtual is
// false) is not a known virtual interface.
func usable(i Info, allowVirtual bool) bool {
	if !i.Up || i.Loopback || i.HardwareAddr == "" {
		return false
	}
	if len(parseMAC(i.HardwareAddr)) != 6 {
		return false
	}
	if !allowVirtual && isVirtual(i.Name) {
		return false
	}
	return true
}

func parseMAC(s string) []byte {
	hw, err := net.ParseMAC(s)
	if err != nil {
		return nil
	}
	return hw
}

// Default returns the first up, non-loopback, non-virtual interface with a
// 6-byte EUI-48 hardware address. If none qualifies it falls back to the first
// up, non-loopback, 6-byte-MAC interface (including virtuals).
func Default() (Info, error) {
	all, err := List()
	if err != nil {
		return Info{}, err
	}
	for _, i := range all {
		if usable(i, false) {
			return i, nil
		}
	}
	for _, i := range all {
		if usable(i, true) {
			return i, nil
		}
	}
	return Info{}, fmt.Errorf("no usable interface found (need up, non-loopback, with a 6-byte hardware address)")
}

// Find returns the interface whose name matches name (case-insensitive).
func Find(name string) (Info, error) {
	all, err := List()
	if err != nil {
		return Info{}, err
	}
	want := strings.ToLower(name)
	for _, i := range all {
		if strings.ToLower(i.Name) == want {
			return i, nil
		}
	}
	return Info{}, fmt.Errorf("interface %q not found", name)
}
