//go:build darwin

package platform

import (
	"os/exec"
	"strings"
)

// DetectWiFiInterface returns the hardware interface name (e.g. en0) used by
// the macOS Wi-Fi service, or "" if it cannot be determined. It parses the
// output of `networksetup -listallhardwareports`:
//
//	Hardware Port: Wi-Fi
//	Device: en0
//	Ethernet Address: ...
func DetectWiFiInterface() string {
	out, err := exec.Command("networksetup", "-listallhardwareports").Output()
	if err != nil {
		return ""
	}
	lines := strings.Split(string(out), "\n")
	for i, line := range lines {
		if strings.Contains(line, "Wi-Fi") {
			// The Device: line follows.
			for j := i + 1; j < len(lines); j++ {
				if d, ok := stripPrefix(lines[j], "Device:"); ok {
					return strings.TrimSpace(d)
				}
				if strings.HasPrefix(lines[j], "Hardware Port:") {
					break
				}
			}
		}
	}
	return ""
}

func stripPrefix(s, prefix string) (string, bool) {
	if !strings.HasPrefix(s, prefix) {
		return "", false
	}
	return s[len(prefix):], true
}
