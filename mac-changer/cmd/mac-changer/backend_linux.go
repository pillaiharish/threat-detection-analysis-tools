//go:build linux

package main

import (
	"mac-changer/internal/platform"
)

func selectBackendOS(ifaceName string) (platform.Backend, error) {
	return platform.LinuxBackend{}, nil
}
