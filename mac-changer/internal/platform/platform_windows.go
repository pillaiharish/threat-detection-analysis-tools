//go:build windows

// Windows implementation: writes the NetworkAddress value to the NIC's
// registry key and restarts the adapter via netsh.
//
// NOTE: This code is provided for completeness but is NOT tested. Windows
// stores the spoofed MAC at
//   HKLM\SYSTEM\CurrentControlSet\Control\Class\{4D36E972-E325-11CE-BFC1-08002BE10318}\<subkey>\NetworkAddress
// as a REG_SZ of 12 uppercase hex digits with no separators. The subkey is the
// NIC's instance ordinal (e.g. "0001"), NOT the NIC GUID — the GUID is stored
// as the NetCfgInstanceId value inside that subkey. Pass the subkey name via
// -iface "<adapter>:<subkey>". The change requires admin rights and an
// adapter disable/enable cycle to take effect.

package platform

import (
	"fmt"
	"net"
	"os/exec"
	"time"

	"golang.org/x/sys/windows/registry"
)

const nicClassKey = `SYSTEM\CurrentControlSet\Control\Class\{4D36E972-E325-11CE-BFC1-08002BE10318}`

// restartDwell is how long we wait between netsh disable and enable. Without
// this, enable can race the NDIS state machine and leave the adapter stuck.
const restartDwell = 1500 * time.Millisecond

type WindowsBackend struct {
	// NICSubkey is the instance-ordinal subkey under the class key for the
	// target adapter (e.g. "0001"). The caller must resolve it (Device Manager
	// -> Details -> "Driver key" shows the trailing ordinal).
	NICSubkey string
}

func (b WindowsBackend) IsPrivileged() (bool, error) {
	// Best-effort elevation check via "net session"; a non-zero exit means the
	// process is not running with admin rights. This is fragile (the Server
	// service can be stopped on client SKUs) but avoids pulling in the
	// OpenProcessToken/GetTokenInformation APIs. Output is discarded to avoid
	// leaking noise to the user.
	cmd := exec.Command("net", "session")
	cmd.Stdout = nil
	cmd.Stderr = nil
	if err := cmd.Run(); err != nil {
		return false, nil
	}
	return true, nil
}

func (b WindowsBackend) ChangeMAC(ifaceName, newMAC string) error {
	if b.NICSubkey == "" {
		return fmt.Errorf("windows backend requires NICSubkey to be set (instance ordinal under %s)", nicClassKey)
	}
	// Normalize first (validates + canonical lowercase colon form), then
	// convert to the 12-uppercase-hex no-separator form Windows expects.
	canonical, err := normalizeMAC(newMAC)
	if err != nil {
		return err
	}
	// canonical is lowercase aa:bb:cc:dd:ee:ff from net.HardwareAddr.String();
	// strip colons and uppercase to match the Windows NetworkAddress convention.
	hw, err := net.ParseMAC(canonical)
	if err != nil {
		return err
	}
	networkAddress := fmt.Sprintf("%02X%02X%02X%02X%02X%02X", hw[0], hw[1], hw[2], hw[3], hw[4], hw[5])

	k, err := registry.OpenKey(registry.LOCAL_MACHINE, nicClassKey+`\`+b.NICSubkey, registry.SET_VALUE|registry.QUERY_VALUE)
	if err != nil {
		return fmt.Errorf("open NIC registry key %s (verify subkey %q exists under %s): %w",
			ifaceName, b.NICSubkey, nicClassKey, err)
	}
	defer k.Close()

	if err := k.SetStringValue("NetworkAddress", networkAddress); err != nil {
		return fmt.Errorf("set NetworkAddress: %w", err)
	}

	// Restart the adapter so the new MAC is loaded by the driver. Names with
	// spaces must be quoted for netsh; we wrap them here.
	disableArgs := []string{"interface", "set", "interface", ifaceName, "disable"}
	enableArgs := []string{"interface", "set", "interface", ifaceName, "enable"}

	if err := run("netsh", disableArgs...); err != nil {
		return fmt.Errorf("disable interface: %w", err)
	}
	time.Sleep(restartDwell)
	if err := run("netsh", enableArgs...); err != nil {
		// The adapter is currently disabled. Retry once after a short pause,
		// and if that still fails the user must re-enable manually.
		time.Sleep(restartDwell)
		if err2 := run("netsh", enableArgs...); err2 != nil {
			return fmt.Errorf("enable interface failed (adapter is DISABLED; re-enable manually with `netsh interface set interface %q admin=enable`): %w", ifaceName, err2)
		}
	}
	return nil
}
