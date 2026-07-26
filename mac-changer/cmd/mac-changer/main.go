package main

import (
	"flag"
	"fmt"
	"net"
	"os"

	"mac-changer/internal/iface"
	macpkg "mac-changer/internal/mac"
	"mac-changer/internal/oui"
	"mac-changer/internal/platform"
)

const (
	exitOK      = 0
	exitNotPriv = 2
	exitIface   = 3
	exitBadMAC  = 4
	exitOUI     = 5
	exitGeneric = 1
)

func main() {
	ifaceFlag := flag.String("iface", "", "target network interface (auto-detected if empty)")
	macFlag := flag.String("mac", "", "new MAC address (auto-generated if empty)")
	modeFlag := flag.String("mode", string(macpkg.ModeRealistic),
		fmt.Sprintf("MAC generation mode when -mac is empty: %s|%s|%s",
			macpkg.ModeRealistic, macpkg.ModeLocal, macpkg.ModeKeepOUI))
	listIfaces := flag.Bool("list-ifaces", false, "list all interfaces and exit")
	dryRun := flag.Bool("dry-run", false, "print actions without executing")
	refreshOUI := flag.Bool("refresh-oui", false, "force re-download of the OUI registry")
	printOUI := flag.Int("print-oui", 0, "print N random sample OUI entries and exit")
	flag.Parse()

	if *printOUI < 0 {
		fmt.Fprintf(os.Stderr, "error: -print-oui must be >= 0 (got %d)\n", *printOUI)
		os.Exit(exitGeneric)
	}
	if *printOUI > 0 {
		if err := runPrintOUI(*printOUI, *refreshOUI); err != nil {
			fmt.Fprintf(os.Stderr, "error: %v\n", err)
			os.Exit(exitOUI)
		}
		os.Exit(exitOK)
	}

	if *listIfaces {
		if err := runListIfaces(); err != nil {
			fmt.Fprintf(os.Stderr, "error: %v\n", err)
			os.Exit(exitGeneric)
		}
		os.Exit(exitOK)
	}

	// Resolve interface.
	var target iface.Info
	if *ifaceFlag == "" {
		t, err := iface.Default()
		if err != nil {
			fmt.Fprintf(os.Stderr, "error: %v\n", err)
			os.Exit(exitIface)
		}
		target = t
	} else {
		t, err := iface.Find(*ifaceFlag)
		if err != nil {
			fmt.Fprintf(os.Stderr, "error: %v\n", err)
			os.Exit(exitIface)
		}
		target = t
	}
	fmt.Printf("Target interface: %s (current MAC %s)\n", target.Name, currentOrUnknown(target.HardwareAddr))

	// Resolve new MAC.
	newMAC := *macFlag
	if newMAC == "" {
		mode := macpkg.Mode(*modeFlag)
		switch mode {
		case macpkg.ModeRealistic, macpkg.ModeLocal, macpkg.ModeKeepOUI:
		default:
			fmt.Fprintf(os.Stderr, "error: unknown -mode %q (want realistic|local|keep-oui)\n", *modeFlag)
			os.Exit(exitGeneric)
		}
		var entries []oui.Entry
		if mode == macpkg.ModeRealistic {
			es, err := oui.Load(*refreshOUI)
			if err != nil {
				fmt.Fprintf(os.Stderr, "error loading OUI registry: %v\n", err)
				os.Exit(exitOUI)
			}
			entries = es
		}
		generated, err := macpkg.Generate(mode, target.HardwareAddr, entries)
		if err != nil {
			fmt.Fprintf(os.Stderr, "error generating MAC: %v\n", err)
			os.Exit(exitBadMAC)
		}
		newMAC = generated
	} else {
		if err := macpkg.Validate(newMAC); err != nil {
			fmt.Fprintf(os.Stderr, "error: %v\n", err)
			os.Exit(exitBadMAC)
		}
	}
	// Normalize to canonical lowercase colon form for consistent display.
	newMAC = normalizeForDisplay(newMAC)
	fmt.Printf("New MAC: %s\n", newMAC)

	// Select backend.
	var backend platform.Backend
	if *dryRun {
		backend = platform.DryRun{Log: printf}
	} else {
		b, err := selectBackend(target.Name)
		if err != nil {
			fmt.Fprintf(os.Stderr, "error: %v\n", err)
			os.Exit(exitGeneric)
		}
		// Privilege check.
		ok, perr := b.IsPrivileged()
		if perr != nil {
			fmt.Fprintf(os.Stderr, "privilege check failed: %v\n", perr)
			os.Exit(exitNotPriv)
		}
		if !ok {
			fmt.Fprintf(os.Stderr, "error: this operation requires elevated privileges (run as root / Administrator)\n")
			os.Exit(exitNotPriv)
		}
		backend = b
	}

	fmt.Printf("Changing MAC on %s...\n", target.Name)
	if err := backend.ChangeMAC(target.Name, newMAC); err != nil {
		fmt.Fprintf(os.Stderr, "error: %v\n", err)
		os.Exit(exitGeneric)
	}

	// Re-read the interface to confirm.
	if !*dryRun {
		updated, err := iface.Find(target.Name)
		if err != nil {
			fmt.Fprintf(os.Stderr, "warning: could not re-read interface to confirm change: %v\n", err)
		} else {
			fmt.Printf("Updated MAC: %s\n", updated.HardwareAddr)
		}
	}
	fmt.Println("Done.")
	os.Exit(exitOK)
}

// selectBackend builds an OS-specific backend. Implementations are split into
// per-OS files (backend_darwin.go, backend_linux.go, backend_windows.go) so
// the build-tagged types resolve correctly.
func selectBackend(ifaceName string) (platform.Backend, error) {
	return selectBackendOS(ifaceName)
}

// normalizeForDisplay parses s and returns net.HardwareAddr.String()
// (lowercase, colon-separated) so the printed "New MAC" line always matches
// the casing that ifconfig/ip/net.Interfaces() report.
func normalizeForDisplay(s string) string {
	hw, err := net.ParseMAC(s)
	if err != nil {
		return s
	}
	return hw.String()
}

func runListIfaces() error {
	all, err := iface.List()
	if err != nil {
		return err
	}
	fmt.Printf("%-16s %-20s %-6s %-9s\n", "NAME", "MAC", "UP", "LOOPBACK")
	for _, i := range all {
		fmt.Printf("%-16s %-20s %-6v %-9v\n", i.Name, currentOrUnknown(i.HardwareAddr), i.Up, i.Loopback)
	}
	return nil
}

func runPrintOUI(n int, refresh bool) error {
	entries, err := oui.Load(refresh)
	if err != nil {
		return err
	}
	if n > len(entries) {
		n = len(entries)
	}
	fmt.Printf("Loaded %d OUI entries; showing %d random samples:\n", len(entries), n)
	for i := 0; i < n; i++ {
		e, err := oui.RandomOUI(entries)
		if err != nil {
			return err
		}
		fmt.Printf("  %s  %s\n", e.OUI, e.Vendor)
	}
	return nil
}

func currentOrUnknown(s string) string {
	if s == "" {
		return "(unknown)"
	}
	return s
}

func printf(format string, args ...any) {
	if !endsWithNewline(format) {
		format += "\n"
	}
	fmt.Printf(format, args...)
}

func endsWithNewline(s string) bool {
	return len(s) > 0 && s[len(s)-1] == '\n'
}
