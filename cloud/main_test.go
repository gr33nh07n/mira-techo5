package main

import (
	"context"
	api "github.com/HuskerMinion/techo5/echod/pkg/addonapi"
	"testing"
	"time"
)

type store map[string]int

func (s store) PutImage(_ context.Context, k string, data []byte) (api.ImageBudget, error) {
	w, h, err := api.ImageDimensions(data)
	s[k] = api.ImageCost(w, h, len(data))
	return api.ImageBudget{}, err
}
func TestFaces(t *testing.T) {
	s := store{}
	check := func(p api.Block, e error) {
		t.Helper()
		if e != nil {
			t.Fatal(e)
		}
		if err := api.ValidCanvas(p, api.LookOptions{Face: true}, nil); err != nil {
			t.Fatal(err)
		}
		used := 0
		for _, n := range s {
			used += n
		}
		if used > api.MaxImageBudget {
			t.Fatal(used)
		}
	}
	check(menu(t.Context(), s))
	for _, v := range []struct{ h, m, want int }{{6, 29, 0}, {6, 30, 1}, {11, 59, 1}, {12, 0, 2}, {19, 29, 2}, {19, 30, 0}, {0, 0, 0}} {
		at := time.Date(2026, 7, 11, v.h, v.m, 0, 0, location("Europe/London"))
		if phase(at) != v.want {
			t.Fatal(at)
		}
		check(home(t.Context(), s, at))
	}
}
func TestTaps(t *testing.T) {
	t0 := time.Now()
	for _, id := range tiles {
		var f face
		if f.tap(t0, id) != "" || f.tap(t0, "open") != "" || f.tap(t0, id) != "" || f.tap(t0.Add(time.Second), "other") != "" || f.tap(t0.Add(time.Second), id) != id || f.tap(t0.Add(3*time.Second), id) != "" {
			t.Fatal(id)
		}
		f.tap(t0.Add(4*time.Second), "open")
		if f.tap(t0.Add(34*time.Second), id) != "" {
			t.Fatal("expired")
		}
	}
}

func TestDeviceLocation(t *testing.T) {
	for _, tc := range []struct {
		zone           string
		winter, summer int
	}{{"MST7MDT,M3.2.0,M11.1.0", -7, -6}, {"Europe/London", 0, 1}, {"Local", 0, 1}, {"", 0, 1}, {"Invalid/Test", 0, 1}} {
		for month, want := range map[time.Month]int{1: tc.winter, 7: tc.summer} {
			_, off := time.Date(2026, month, 1, 12, 0, 0, 0, location(tc.zone)).Zone()
			if off != want*3600 {
				t.Fatal(tc, month, off)
			}
		}
	}
}
