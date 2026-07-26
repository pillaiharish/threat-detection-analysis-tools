//go:build windows

package main

import (
	"fmt"

	"mac-changer/internal/platform"
)

func selectBackendOS(ifaceName string) (platform.Backend, error) {
	// On Windows the registry subkey (instance ordinal like "0001", NOT the NIC
	// GUID) is required. Pass it through the -iface flag as
	// "<adapterName>:<subkey>". The subkey is found under
	// HKLM\SYSTEM\CurrentControlSet\Control\Class\{4D36E972-...}\<subkey>; the
	// NIC GUID is stored as the NetCfgInstanceId value inside that subkey.
	_, subkey := splitWindowsSubkey(ifaceName)
	if subkey == "" {
		return nil, fmt.Errorf("on Windows, pass -iface <adapterName>:<registrySubkey> (instance ordinal like 0001)")
	}
	return platform.WindowsBackend{NICSubkey: subkey}, nil
}

// splitWindowsSubkey splits -iface "<name>:<subkey>" on the LAST ':' (subkeys
// like "0001" contain no ':'). Returns ("", "") if no colon present.
func splitWindowsSubkey(s string) (name, subkey string) {
	for i := len(s) - 1; i >= 0; i-- {
		if s[i] == ':' {
			return s[:i], s[i+1:]
		}
	}
	return s, ""
}
