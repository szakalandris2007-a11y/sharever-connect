package main

import (
	"errors"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
	"testing"
)

func TestTransfersStayInTheTransferFolder(t *testing.T) {
	root := filepath.Join(t.TempDir(), "handover")
	outside := t.TempDir()
	if err := os.MkdirAll(filepath.Join(root, "crew"), 0o700); err != nil {
		t.Fatal(err)
	}
	e := &Engine{cfg: EngineConfig{TransferRoot: root}}
	for _, ok := range []string{filepath.Join(root, "crew", "a.sharever-world"), filepath.Join(root, "pull", "new", "x")} {
		if err := e.confine(ok); err != nil {
			t.Errorf("%s refused: %v", ok, err)
		}
	}
	for _, bad := range []string{
		filepath.Join(outside, "secret.txt"),
		root,
		filepath.Join(root, "..", "elsewhere", "x"),
		filepath.Join(root+"-evil", "x"),
	} {
		if err := e.confine(bad); !errors.Is(err, errTransfer) {
			t.Errorf("%s accepted (err %v)", bad, err)
		}
	}
	link := filepath.Join(root, "link")
	err := os.Symlink(outside, link)
	if err != nil && runtime.GOOS == "windows" { // no symlink right: a junction needs none
		err = exec.Command("cmd", "/c", "mklink", "/J", link, outside).Run()
	}
	if err == nil {
		if err := e.confine(filepath.Join(root, "link", "secret.txt")); !errors.Is(err, errTransfer) {
			t.Errorf("a path through a link was accepted (err %v)", err)
		}
	} else {
		t.Logf("no symlink rights here (%v): the link case is not checked", err)
	}
	if err := (&Engine{}).confine(filepath.Join(outside, "x")); err != nil {
		t.Errorf("no root set: %v", err)
	}
}
