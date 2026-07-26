package platform

import (
	"fmt"
	"net"
	"os/exec"
	"strings"
)

// run executes name with args and returns an error that includes the trimmed
// combined output. It is shared by all OS-specific backends.
func run(name string, args ...string) error {
	cmd := exec.Command(name, args...)
	out, err := cmd.CombinedOutput()
	if err != nil {
		const maxOut = 256
		s := strings.TrimSpace(string(out))
		if len(s) > maxOut {
			s = s[:maxOut] + "..."
		}
		return fmt.Errorf("%s: %w (%s)", name, err, s)
	}
	return nil
}

// normalizeMAC parses s via net.ParseMAC and returns the canonical 6-byte
// lowercase colon-separated form. User input that ParseMAC accepts
// (aa-bb-cc-dd-ee-ff, AABBCCDDEEFF, aa:bb:cc:dd:ee:ff) is normalized into the
// form that ifconfig/ip/netsh expect. Returns an error for non-EUI-48 MACs.
func normalizeMAC(s string) (string, error) {
	hw, err := net.ParseMAC(s)
	if err != nil {
		return "", fmt.Errorf("invalid MAC %q: %w", s, err)
	}
	if len(hw) != 6 {
		return "", fmt.Errorf("invalid MAC %q: expected 6 bytes, got %d", s, len(hw))
	}
	return hw.String(), nil
}
