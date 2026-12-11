//go:build windows

package main

import (
	"os"
	"path/filepath"
	"testing"

	"golang.org/x/sys/windows"
)

// A transfer folder given in 8.3 short form (a long or accented user name) and a file named in long form are
// the same place; a short-form file under a long-form root too.
func TestTheTransferFolderInShortFormIsTheSameFolder(t *testing.T) {
	long := filepath.Join(t.TempDir(), "Löng Hándover Folder")
	if err := os.MkdirAll(filepath.Join(long, "crew"), 0o700); err != nil {
		t.Fatal(err)
	}
	p, _ := windows.UTF16PtrFromString(long)
	buf := make([]uint16, windows.MAX_LONG_PATH)
	n, err := windows.GetShortPathName(p, &buf[0], uint32(len(buf)))
	short := windows.UTF16ToString(buf[:n])
	if err != nil || n == 0 || short == long {
		t.Skip("this volume makes no 8.3 names")
	}
	for _, c := range []struct{ root, file string }{
		{short, filepath.Join(long, "crew", "a.sharever-world")},
		{long, filepath.Join(short, "crew", "a.sharever-world")},
		{short, filepath.Join(short, "pull", "new", "x")},
	} {
		e := &Engine{cfg: EngineConfig{TransferRoot: c.root}}
		if err := e.confine(c.file); err != nil {
			t.Errorf("root %s, file %s refused: %v", c.root, c.file, err)
		}
	}
}
