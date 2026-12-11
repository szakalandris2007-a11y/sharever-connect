//go:build windows

package main

import (
	"path/filepath"

	"golang.org/x/sys/windows"
)

// longPath gives a path in its long form: an 8.3 short name (C:\Users\RUNNER~1, a long or accented
// user name) and its long name are the same folder, and the transfer folder check must say so.
// The part that doesn't exist yet is kept as given.
func longPath(path string) string {
	path = filepath.Clean(path)
	rest := ""
	for at := path; ; {
		p, err := windows.UTF16PtrFromString(at)
		if err != nil {
			return path
		}
		buf := make([]uint16, windows.MAX_LONG_PATH)
		if n, err := windows.GetLongPathName(p, &buf[0], uint32(len(buf))); err == nil && n > 0 && int(n) < len(buf) {
			return filepath.Join(windows.UTF16ToString(buf[:n]), rest)
		}
		parent := filepath.Dir(at)
		if parent == at {
			return path
		}
		rest = filepath.Join(filepath.Base(at), rest)
		at = parent
	}
}
