//go:build !windows

package main

import "path/filepath"

func longPath(path string) string { return filepath.Clean(path) }
