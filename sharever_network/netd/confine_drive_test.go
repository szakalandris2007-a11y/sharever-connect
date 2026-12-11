package main

import (
	"runtime"
	"testing"
)

// The transfer folder may be on any drive, in any letter case Windows hands out; nothing outside it passes.
func TestConfineOnAnotherDrive(t *testing.T) {
	if runtime.GOOS != "windows" {
		t.Skip("drive letters are Windows-only")
	}
	e := &Engine{cfg: EngineConfig{TransferRoot: `Q:\Games\Sharever\handover`}}
	for _, ok := range []string{`Q:\Games\Sharever\handover\w1\save.zip`, `q:\games\sharever\HANDOVER\w1\x.part`} {
		if err := e.confine(ok); err != nil {
			t.Errorf("%s refused: %v", ok, err)
		}
	}
	for _, bad := range []string{`C:\Games\Sharever\handover\w1\save.zip`, `Q:\Games\Sharever\other.zip`,
		`Q:\Games\Sharever\handover`, `Q:\Games\Sharever\handover\..\x.zip`} {
		if err := e.confine(bad); err == nil {
			t.Errorf("%s allowed", bad)
		}
	}
}
