//go:build windows

package main

import (
	"os"
	"os/exec"
	"regexp"
	"strings"
	"testing"

	"golang.org/x/sys/windows"
)

// Every console tool netd starts runs without a window (0.4.8): netd has no console, so a plain
// exec.Command flashes a new console window on the desktop.
func TestConsoleToolsRunHidden(t *testing.T) {
	cmd := hidden(exec.Command("netsh", "help"))
	if cmd.SysProcAttr == nil || !cmd.SysProcAttr.HideWindow || cmd.SysProcAttr.CreationFlags&windows.CREATE_NO_WINDOW == 0 {
		t.Fatalf("hidden() did not hide the window: %+v", cmd.SysProcAttr)
	}
	entries, _ := os.ReadDir(".")
	bare := regexp.MustCompile(`(^|[^(])exec\.Command\(`)
	for _, e := range entries {
		name := e.Name()
		if !strings.HasSuffix(name, "_windows.go") && !(strings.HasSuffix(name, ".go") && !strings.Contains(name, "_")) {
			continue
		}
		data, _ := os.ReadFile(name)
		for i, line := range strings.Split(string(data), "\n") {
			if bare.MatchString(line) && !strings.Contains(line, "hidden(exec.Command(") {
				t.Errorf("%s:%d starts a process without hidden(): %s", name, i+1, strings.TrimSpace(line))
			}
		}
	}
}
