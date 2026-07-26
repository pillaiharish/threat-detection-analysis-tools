//go:build darwin

package main

import (
	"mac-changer/internal/platform"
)

func selectBackendOS(ifaceName string) (platform.Backend, error) {
	return platform.DarwinBackend{WiFiInterface: platform.DetectWiFiInterface()}, nil
}
