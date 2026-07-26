package mac

import (
	"crypto/rand"
	"fmt"
	"math/big"
	"net"
	"strings"

	"mac-changer/internal/oui"
)

type Mode string

const (
	ModeRealistic Mode = "realistic" // OUI from registry + random NIC suffix
	ModeLocal     Mode = "local"     // locally-administered address (LAM bit set)
	ModeKeepOUI   Mode = "keep-oui"  // keep current OUI, randomize suffix
)

// Generate produces a MAC address string of form AA:BB:CC:DD:EE:FF.
// mode selects the strategy; currentMAC is used only for ModeKeepOUI.
// entries supplies OUI prefixes for ModeRealistic (may be nil otherwise).
func Generate(mode Mode, currentMAC string, entries []oui.Entry) (string, error) {
	switch mode {
	case ModeRealistic:
		if len(entries) == 0 {
			return "", fmt.Errorf("no OUI entries available for realistic mode")
		}
		e, err := oui.RandomOUI(entries)
		if err != nil {
			return "", err
		}
		suffix, err := randomSuffix(3)
		if err != nil {
			return "", err
		}
		return e.OUI + ":" + suffix, nil

	case ModeLocal:
		// RFC 7042: set the locally-administered bit (second-least-significant
		// bit of the first octet) and clear the multicast bit.
		b0, err := randomByte()
		if err != nil {
			return "", err
		}
		b0 = (b0 & 0xFC) | 0x02
		rest, err := randomBytes(5)
		if err != nil {
			return "", err
		}
		full := append([]byte{b0}, rest...)
		return formatHW(full), nil

	case ModeKeepOUI:
		hw, err := net.ParseMAC(currentMAC)
		if err != nil || len(hw) != 6 {
			return "", fmt.Errorf("invalid current MAC for keep-oui mode: %q", currentMAC)
		}
		suffix, err := randomSuffix(3)
		if err != nil {
			return "", err
		}
		return fmt.Sprintf("%02X:%02X:%02X:%s", hw[0], hw[1], hw[2], suffix), nil

	default:
		return "", fmt.Errorf("unknown mode %q", mode)
	}
}

// Validate checks that s is a valid EUI-48 MAC address.
func Validate(s string) error {
	hw, err := net.ParseMAC(s)
	if err != nil {
		return fmt.Errorf("invalid MAC %q: %w", s, err)
	}
	if len(hw) != 6 {
		return fmt.Errorf("invalid MAC %q: expected 6 bytes, got %d", s, len(hw))
	}
	return nil
}

// StripSeparators returns the MAC as 12 uppercase hex digits with no separators,
// suitable for the Windows registry NetworkAddress value.
func StripSeparators(s string) (string, error) {
	hw, err := net.ParseMAC(s)
	if err != nil {
		return "", err
	}
	if len(hw) != 6 {
		return "", fmt.Errorf("expected 6-byte MAC, got %d", len(hw))
	}
	return fmt.Sprintf("%02X%02X%02X%02X%02X%02X", hw[0], hw[1], hw[2], hw[3], hw[4], hw[5]), nil
}

func randomByte() (byte, error) {
	n, err := rand.Int(rand.Reader, big.NewInt(256))
	if err != nil {
		return 0, err
	}
	return byte(n.Int64()), nil
}

func randomBytes(n int) ([]byte, error) {
	out := make([]byte, n)
	for i := range out {
		b, err := randomByte()
		if err != nil {
			return nil, err
		}
		out[i] = b
	}
	return out, nil
}

// randomSuffix returns n octets formatted as "XX:XX:XX" (lowercased, no leading colon).
func randomSuffix(n int) (string, error) {
	parts := make([]string, n)
	for i := 0; i < n; i++ {
		b, err := randomByte()
		if err != nil {
			return "", err
		}
		parts[i] = fmt.Sprintf("%02X", b)
	}
	return strings.Join(parts, ":"), nil
}

func formatHW(b []byte) string {
	parts := make([]string, len(b))
	for i, v := range b {
		parts[i] = fmt.Sprintf("%02X", v)
	}
	return strings.Join(parts, ":")
}
