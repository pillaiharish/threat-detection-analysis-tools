package platform

// Backend is implemented by each OS-specific package to perform the actual
// MAC-address change. Implementations live in platform_darwin.go,
// platform_linux.go, and platform_windows.go, selected via build tags.
type Backend interface {
	// ChangeMAC brings the interface down, sets its MAC, and brings it back up.
	ChangeMAC(ifaceName, newMAC string) error
	// IsPrivileged reports whether the process has the rights required to
	// perform a MAC change on this OS.
	IsPrivileged() (bool, error)
}

// DryRun is a no-op Backend that only records the actions it would take.
type DryRun struct {
	Log func(format string, args ...any)
}

func (d DryRun) ChangeMAC(ifaceName, newMAC string) error {
	d.Log("[dry-run] would change MAC of %s to %s (down -> set -> up)", ifaceName, newMAC)
	return nil
}

func (d DryRun) IsPrivileged() (bool, error) { return true, nil }
