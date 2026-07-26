//go:build linux

package platform

import (
	"fmt"
	"os"
	"os/exec"
)

type LinuxBackend struct{}

func (LinuxBackend) IsPrivileged() (bool, error) {
	return os.Geteuid() == 0, nil
}

func (LinuxBackend) ChangeMAC(ifaceName, newMAC string) error {
	mac, err := normalizeMAC(newMAC)
	if err != nil {
		return err
	}
	newMAC = mac

	if _, err := exec.LookPath("ip"); err == nil {
		if err := run("ip", "link", "set", ifaceName, "down"); err != nil {
			return fmt.Errorf("ip link set %s down: %w", ifaceName, err)
		}
		if err := run("ip", "link", "set", ifaceName, "address", newMAC); err != nil {
			// Best-effort: restore the interface to up on partial failure.
			_ = run("ip", "link", "set", ifaceName, "up")
			return fmt.Errorf("ip link set %s address %s: %w", ifaceName, newMAC, err)
		}
		if err := run("ip", "link", "set", ifaceName, "up"); err != nil {
			return fmt.Errorf("ip link set %s up: %w", ifaceName, err)
		}
		return nil
	}

	if _, err := exec.LookPath("ifconfig"); err != nil {
		return fmt.Errorf("neither ip(8) nor ifconfig(8) found on PATH: %w", err)
	}
	if err := run("ifconfig", ifaceName, "down"); err != nil {
		return fmt.Errorf("ifconfig %s down: %w", ifaceName, err)
	}
	if err := run("ifconfig", ifaceName, "hw", "ether", newMAC); err != nil {
		_ = run("ifconfig", ifaceName, "up")
		return fmt.Errorf("ifconfig %s hw ether %s: %w", ifaceName, newMAC, err)
	}
	if err := run("ifconfig", ifaceName, "up"); err != nil {
		return fmt.Errorf("ifconfig %s up: %w", ifaceName, err)
	}
	return nil
}
