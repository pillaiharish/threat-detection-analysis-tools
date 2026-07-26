//go:build darwin

package platform

import (
	"fmt"
	"os"
	"strings"
)

type DarwinBackend struct {
	// WiFiInterface, if non-empty and matching ifaceName, triggers Wi-Fi
	// disassociation before the change so the new MAC sticks.
	WiFiInterface string
}

func (DarwinBackend) IsPrivileged() (bool, error) {
	return os.Geteuid() == 0, nil
}

func (b DarwinBackend) ChangeMAC(ifaceName, newMAC string) error {
	// Normalize the MAC to canonical colon-separated lowercase form so that
	// user input accepted by net.ParseMAC (aa-bb-cc..., AABBCCDDEEFF) is shaped
	// into the form ifconfig expects.
	mac, err := normalizeMAC(newMAC)
	if err != nil {
		return err
	}
	newMAC = mac

	isWiFi := strings.EqualFold(ifaceName, b.WiFiInterface) && b.WiFiInterface != ""

	if isWiFi {
		if err := run("networksetup", "-setairportpower", ifaceName, "off"); err != nil {
			return fmt.Errorf("disable Wi-Fi: %w", err)
		}
	}

	if err := run("ifconfig", ifaceName, "down"); err != nil {
		return fmt.Errorf("ifconfig %s down: %w", ifaceName, err)
	}
	if err := run("ifconfig", ifaceName, "ether", newMAC); err != nil {
		// Best-effort: bring the interface back up before returning so we do
		// not leave the host with a down NIC on a partial failure.
		_ = run("ifconfig", ifaceName, "up")
		return fmt.Errorf("ifconfig %s ether %s: %w", ifaceName, newMAC, err)
	}
	if err := run("ifconfig", ifaceName, "up"); err != nil {
		return fmt.Errorf("ifconfig %s up: %w", ifaceName, err)
	}

	if isWiFi {
		_ = run("networksetup", "-setairportpower", ifaceName, "on")
	}
	return nil
}
