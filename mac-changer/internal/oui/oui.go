package oui

import (
	"bufio"
	"crypto/rand"
	"encoding/gob"
	"fmt"
	"io"
	"math/big"
	"net/http"
	"os"
	"path/filepath"
	"regexp"
	"strings"
	"time"
)

const (
	SourceURL    = "https://standards-oui.ieee.org/oui/oui.txt"
	CacheTTL     = 30 * 24 * time.Hour
	cacheDirName = "mac-changer"
	textName     = "oui.txt"
	parsedName   = "oui.gob"
)

// Entry pairs an OUI prefix (e.g. "28:6F:B9") with its vendor name.
type Entry struct {
	OUI    string
	Vendor string
}

var ouiLine = regexp.MustCompile(`^([0-9A-Fa-f]{6})\s+\(base 16\)\s+(.*)$`)

// cacheDir returns the absolute path to the OUI cache directory.
func cacheDir() (string, error) {
	base, err := os.UserCacheDir()
	if err != nil {
		return "", err
	}
	return filepath.Join(base, cacheDirName), nil
}

// Load returns the parsed OUI list, downloading and re-parsing as needed.
// forceRefresh bypasses the TTL check. On download failure we fall back to:
//  1. a stale parsed gob (if one exists, even if older than TTL)
//  2. a stale text file (if present)
//  3. the download error otherwise
func Load(forceRefresh bool) ([]Entry, error) {
	dir, err := cacheDir()
	if err != nil {
		return nil, err
	}
	parsedPath := filepath.Join(dir, parsedName)
	textPath := filepath.Join(dir, textName)

	if !forceRefresh {
		if entries, err := loadGob(parsedPath); err == nil && freshEnough(parsedPath) {
			return entries, nil
		}
	}

	if err := os.MkdirAll(dir, 0o755); err != nil {
		return nil, err
	}

	if err := download(textPath); err != nil {
		// Try stale gob first (it is pre-parsed and may be usable even if old).
		if entries, gerr := loadGob(parsedPath); gerr == nil {
			return entries, nil
		}
		// Then stale text file.
		if _, statErr := os.Stat(textPath); statErr == nil {
			if entries, perr := parseFile(textPath); perr == nil {
				_ = saveGob(parsedPath, entries)
				return entries, nil
			}
		}
		return nil, fmt.Errorf("download OUI registry: %w", err)
	}

	entries, err := parseFile(textPath)
	if err != nil {
		return nil, err
	}
	if err := saveGob(parsedPath, entries); err != nil {
		return nil, err
	}
	return entries, nil
}

func freshEnough(path string) bool {
	fi, err := os.Stat(path)
	if err != nil {
		return false
	}
	return time.Since(fi.ModTime()) < CacheTTL
}

// download fetches the OUI registry from SourceURL and writes it to dst
// atomically: it streams into dst+".tmp" and renames only after the write
// succeeds, so a failed download never corrupts a previously-good cache file.
func download(dst string) error {
	req, err := http.NewRequest(http.MethodGet, SourceURL, nil)
	if err != nil {
		return err
	}
	// IEEE rate-limits Go's default User-Agent; declare a real client.
	req.Header.Set("User-Agent", "mac-changer/1.0 (+https://github.com/anomalyco/threat-detection-analysis-tools)")
	resp, err := http.DefaultClient.Do(req)
	if err != nil {
		return err
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		return fmt.Errorf("HTTP %d", resp.StatusCode)
	}

	tmp := dst + ".tmp"
	f, err := os.Create(tmp)
	if err != nil {
		return err
	}
	_, copyErr := io.Copy(f, resp.Body)
	// Always close the temp file; if Close fails after a successful Copy we
	// must surface that error (buffers may not have been flushed).
	closeErr := f.Close()
	if copyErr != nil {
		_ = os.Remove(tmp)
		return copyErr
	}
	if closeErr != nil {
		_ = os.Remove(tmp)
		return fmt.Errorf("close temp file: %w", closeErr)
	}
	if err := os.Rename(tmp, dst); err != nil {
		_ = os.Remove(tmp)
		return fmt.Errorf("rename %s -> %s: %w", tmp, dst, err)
	}
	return nil
}

func parseFile(path string) ([]Entry, error) {
	f, err := os.Open(path)
	if err != nil {
		return nil, err
	}
	defer f.Close()

	var entries []Entry
	sc := bufio.NewScanner(f)
	sc.Buffer(make([]byte, 0, 64*1024), 1024*1024)
	for sc.Scan() {
		line := strings.TrimSpace(sc.Text())
		m := ouiLine.FindStringSubmatch(line)
		if m == nil {
			continue
		}
		hex := strings.ToUpper(m[1])
		oui := fmt.Sprintf("%s:%s:%s", hex[0:2], hex[2:4], hex[4:6])
		entries = append(entries, Entry{OUI: oui, Vendor: strings.TrimSpace(m[2])})
	}
	if err := sc.Err(); err != nil {
		return nil, err
	}
	if len(entries) == 0 {
		return nil, fmt.Errorf("no OUI entries parsed from %s", path)
	}
	return entries, nil
}

func loadGob(path string) ([]Entry, error) {
	f, err := os.Open(path)
	if err != nil {
		return nil, err
	}
	defer f.Close()
	var entries []Entry
	if err := gob.NewDecoder(f).Decode(&entries); err != nil {
		return nil, err
	}
	return entries, nil
}

func saveGob(path string, entries []Entry) error {
	tmp := path + ".tmp"
	f, err := os.Create(tmp)
	if err != nil {
		return err
	}
	encErr := gob.NewEncoder(f).Encode(&entries)
	closeErr := f.Close()
	if encErr != nil {
		_ = os.Remove(tmp)
		return encErr
	}
	if closeErr != nil {
		_ = os.Remove(tmp)
		return fmt.Errorf("close temp gob: %w", closeErr)
	}
	if err := os.Rename(tmp, path); err != nil {
		_ = os.Remove(tmp)
		return fmt.Errorf("rename %s -> %s: %w", tmp, path, err)
	}
	return nil
}

// RandomOUI returns one OUI prefix chosen uniformly at random from the list.
func RandomOUI(entries []Entry) (Entry, error) {
	if len(entries) == 0 {
		return Entry{}, fmt.Errorf("empty OUI list")
	}
	n, err := rand.Int(rand.Reader, big.NewInt(int64(len(entries))))
	if err != nil {
		return Entry{}, err
	}
	return entries[n.Int64()], nil
}
